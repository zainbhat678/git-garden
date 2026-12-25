"""Core scanning logic. Stdlib only; shells out to the user's git.

Read-only guarantee: every git invocation runs with
``--no-optional-locks`` and ``GIT_OPTIONAL_LOCKS=0`` so git never
refreshes/writes the index, and ``GIT_TERMINAL_PROMPT=0`` so it can
never block waiting for credentials. Repo-controlled config that could
execute a command (fsmonitor, alternate-refs command, signature
verification) or write caches (untracked cache) is overridden off, and
the pager is disabled. No network commands are run.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

# Directories never descended into while searching for repos.
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".tox",
    "vendor", "target", ".next", ".terraform", ".gradle", "Pods",
    ".cache", "bower_components",
}

_CONFLICT_CODES = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
_AHEAD_RE = re.compile(r"ahead (\d+)")
_BEHIND_RE = re.compile(r"behind (\d+)")

# Inherited GIT_* variables (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE,
# GIT_CONFIG_COUNT/KEY/VALUE, ...) would make every "-C repo" call inspect
# some other repository, or inject config. Strip them all; git then finds
# each repo from its path alone, exactly as a plain `git -C` in a shell.
def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        # Porcelain output is locale-stable, but error text is not; pin it.
        "LC_ALL": "C",
    })
    return env


@dataclass
class RepoStatus:
    path: str
    name: str
    branch: str | None = None
    detached: bool = False
    bare: bool = False
    dirty_files: int = 0          # tracked files modified/staged/deleted/renamed
    untracked_files: int = 0      # untracked entries (a new dir counts once)
    conflicted_files: int = 0     # unmerged paths
    ahead: int = 0
    behind: int = 0
    has_upstream: bool = False
    upstream_gone: bool = False    # upstream branch was deleted on the remote
    stash_count: int = 0
    # Interrupted multi-step operation: "merge", "rebase", "cherry-pick",
    # "revert" or "bisect". A conflicted rebase otherwise looks like a
    # plain detached HEAD, which hides the thing needing attention.
    operation: str | None = None
    last_commit_unix: int | None = None
    last_commit_subject: str | None = None
    error: str | None = None
    # Set by scan(): when False, a branch with no upstream is not flagged
    # (for intentionally local-only repos). Not part of the JSON schema.
    flag_no_upstream: bool = True
    # Set by scan(): when False, ahead/behind counts are still reported
    # but do not flag attention (stale tracking refs, offline work).
    flag_ahead_behind: bool = True
    # Filled by the CLI for JSON: disambiguated label / full path.
    display_name: str | None = None

    @property
    def no_upstream(self) -> bool:
        """Commits exist on a branch that tracks nothing: never pushed."""
        return bool(
            self.flag_no_upstream
            and not self.bare
            and not self.detached
            and not self.has_upstream
            and self.last_commit_unix is not None
        )

    @property
    def needs_attention(self) -> bool:
        return bool(
            self.error
            or self.detached
            or self.conflicted_files
            or self.dirty_files
            or self.untracked_files
            or (self.flag_ahead_behind and (self.ahead or self.behind))
            or self.upstream_gone
            or self.no_upstream
            or self.stash_count
            or self.operation
        )

    @property
    def reasons(self) -> list[str]:
        out: list[str] = []
        if self.error:
            out.append(f"error: {self.error}")
        if self.operation:
            out.append(f"{self.operation} in progress")
        if self.detached:
            out.append("detached HEAD")
        if self.conflicted_files:
            out.append(f"{self.conflicted_files} conflicted")
        if self.dirty_files:
            out.append(f"{self.dirty_files} modified")
        if self.untracked_files:
            out.append(f"{self.untracked_files} untracked")
        if self.flag_ahead_behind and self.ahead:
            out.append(f"{self.ahead} unpushed")
        if self.flag_ahead_behind and self.behind:
            out.append(f"{self.behind} behind upstream")
        if self.upstream_gone:
            out.append("upstream gone")
        elif self.no_upstream:
            out.append("no upstream (never pushed?)")
        if self.stash_count:
            noun = "stash" if self.stash_count == 1 else "stashes"
            out.append(f"{self.stash_count} {noun}")
        return out

    def explanations(self) -> list[tuple[str, str]]:
        """(why it matters, suggested next step) per attention reason.

        Repo health should explain itself, not just flag a row red.
        Suggestions are advice only -- git-garden never modifies a repo.
        """
        out: list[tuple[str, str]] = []
        if self.error:
            out.append((f"git could not inspect this repo ({self.error})",
                        "open it and run `git status` to see the problem"))
        if self.operation == "bisect":
            out.append(("a bisect session was started and never finished",
                        "mark commits `git bisect good`/`bad`, or end it "
                        "with `git bisect reset`"))
        elif self.operation:
            out.append((f"a {self.operation} was started and never finished",
                        f"resolve it, then `git {self.operation} --continue` "
                        f"or `--abort`"))
        if self.detached:
            out.append(("HEAD is detached, so new commits belong to no "
                        "branch and can be lost",
                        "create a branch here: `git switch -c <name>`"))
        if self.conflicted_files:
            out.append((f"{self.conflicted_files} file(s) have merge "
                        "conflicts",
                        "edit them, `git add` them, then continue"))
        if self.dirty_files:
            out.append((f"{self.dirty_files} tracked file(s) have "
                        "uncommitted changes",
                        "commit, stash, or discard them"))
        if self.untracked_files:
            out.append((f"{self.untracked_files} untracked entr"
                        f"{'y is' if self.untracked_files == 1 else 'ies are'}"
                        " not in git at all",
                        "`git add` what matters, .gitignore the rest"))
        if self.flag_ahead_behind and self.ahead:
            out.append((f"{self.ahead} commit(s) exist only on this machine",
                        "`git push` before this disk is the only copy"))
        if self.flag_ahead_behind and self.behind:
            out.append((f"upstream has {self.behind} commit(s) you don't",
                        "`git pull` (or rebase) to catch up"))
        if self.upstream_gone:
            out.append(("the upstream branch was deleted on the remote",
                        "push to a new branch, retarget upstream, or "
                        "delete the local branch"))
        elif self.no_upstream:
            out.append(("this branch tracks nothing -- it may never have "
                        "been pushed",
                        "`git push -u origin HEAD` to back it up"))
        if self.stash_count:
            out.append((f"{self.stash_count} stash(es) are sitting forgotten",
                        "`git stash list`, then pop or drop each one"))
        return out

    def to_dict(self, *, explain: bool = False) -> dict:
        d = asdict(self)
        d.pop("flag_no_upstream", None)
        d.pop("flag_ahead_behind", None)
        if d["display_name"] is None:
            d["display_name"] = self.name
        d["needs_attention"] = self.needs_attention
        d["reasons"] = self.reasons
        d["explanations"] = (
            [{"why": why, "next_step": nxt}
             for why, nxt in self.explanations()] if explain else [])
        return d


_HEAD_RE = re.compile(r"^(ref: refs/\S+|[0-9a-f]{40,64})$")

# Files inside .git are repo-controlled; never slurp them unbounded.
_MAX_SMALL_FILE = 4096
_MAX_PACKED_REFS_SCAN = 16 * 1024 * 1024


def _read_bounded(path: Path, limit: int = _MAX_SMALL_FILE) -> str:
    """Read at most ``limit`` bytes of a small .git file as text."""
    with path.open("rb") as fh:
        return fh.read(limit).decode("utf-8", errors="replace")


def _is_bare_repo(path: Path) -> bool:
    """Bare layout, with a HEAD that actually looks like a git HEAD.

    The HEAD-content check stops an ordinary project that merely happens
    to contain HEAD/objects/refs entries being misread as a bare repo.
    """
    if not ((path / "objects").is_dir() and (path / "refs").is_dir()):
        return False
    try:
        head = _read_bounded(path / "HEAD").strip()
        # A HEAD longer than the bound is not a HEAD we trust.
        if len(head) >= _MAX_SMALL_FILE:
            return False
    except OSError:
        return False
    return bool(_HEAD_RE.match(head))


def find_repos(roots: list[Path], max_depth: int = 4, *,
               nested: bool = False,
               errors: list[str] | None = None) -> list[Path]:
    """Find working trees (and bare repos) under roots.

    A repo is a directory containing ``.git`` (directory, or file for
    worktrees/submodules), or a bare repo layout (valid HEAD + objects +
    refs). Repo interiors are not descended into (submodules and nested
    repos excluded) unless ``nested=True``. Symlinked directories are not
    descended into, but a symlink that points straight at a repo counts.
    Overlapping roots are de-duplicated. ``max_depth=0`` checks only the
    roots themselves; a repo directly inside a root is depth 1.
    Unreadable directories are appended to ``errors`` when given, instead
    of being silently skipped.
    """
    found: list[Path] = []
    seen: set[Path] = set()

    def add(candidate: Path) -> None:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved not in seen:
            seen.add(resolved)
            found.append(candidate)

    def is_repo(path: Path) -> bool:
        return (path / ".git").exists() or _is_bare_repo(path)

    for root in roots:
        root = root.expanduser()
        if not root.is_dir():
            continue
        if is_repo(root):
            add(root)
            if not nested or max_depth == 0:
                continue
        elif max_depth == 0:
            continue
        for dirpath, dirnames, _ in os.walk(
                root, onerror=lambda e: errors is not None and errors.append(
                    f"cannot read {e.filename}: {e.strerror or e}")):
            here = Path(dirpath)
            depth = len(here.relative_to(root).parts)
            if depth > 0 and is_repo(here):
                add(here)
                if not nested:
                    dirnames[:] = []  # don't descend into a repo
                    continue
            if depth >= max_depth:
                dirnames[:] = []
                continue
            keep = []
            for d in dirnames:
                if d in SKIP_DIRS:
                    continue
                child = here / d
                if child.is_symlink():
                    # Never descend through a symlink (loops, surprises),
                    # but a link straight to a repo is a repo the user
                    # deliberately placed here.
                    if depth + 1 <= max_depth and child.is_dir() and is_repo(child):
                        add(child)
                    continue
                keep.append(d)
            dirnames[:] = keep
    return sorted(found, key=lambda p: str(p).casefold())


def _git(repo: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "--no-pager", "--no-optional-locks",
         # Repo config must not execute commands or write caches while
         # we inspect: fsmonitor hooks, alternate-refs commands and
         # signature checkers are code execution; the untracked cache
         # writes the index.
         "-c", "core.fsmonitor=false",
         "-c", "core.untrackedCache=false",
         "-c", "core.alternateRefsCommand=",
         "-c", "log.showSignature=false",
         "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, env=_git_env(),
    )


def parse_status_porcelain(text: str, status: RepoStatus) -> RepoStatus:
    """Parse `git status --porcelain=v1 -b` output into status (pure, testable).

    Header forms handled:
      ## main...origin/main [ahead 2, behind 1]
      ## release/1.2.3...origin/release/1.2.3 [gone]
      ## feat.x                      (no upstream; dots in branch names)
      ## HEAD (no branch)            (detached)
      ## No commits yet on main      (empty repo)
    """
    for line in text.splitlines():
        if line.startswith("## "):
            header = line[3:].strip()
            if header == "HEAD (no branch)":
                status.detached = True
                status.branch = None
                continue
            # A branch literally named HEAD (or HEAD-foo) is a branch:
            # "## HEAD", "## HEAD...origin/HEAD [ahead 1]".
            if header.startswith("No commits yet on "):
                status.branch = header.removeprefix("No commits yet on ").strip()
                continue
            track = ""
            if header.endswith("]") and " [" in header:
                header, _, track = header.partition(" [")
                track = track.rstrip("]")
            branch, sep, upstream = header.partition("...")
            status.branch = branch.strip() or None
            status.has_upstream = bool(sep and upstream.strip())
            if a := _AHEAD_RE.search(track):
                status.ahead = int(a.group(1))
            if b := _BEHIND_RE.search(track):
                status.behind = int(b.group(1))
            if "gone" in track:
                status.upstream_gone = True
            continue
        if len(line) < 2 or not line.strip():
            continue
        code = line[:2]
        if code == "??":
            status.untracked_files += 1
        elif code in _CONFLICT_CODES:
            status.conflicted_files += 1
        elif code != "!!":  # ignored entries are never requested, but be safe
            status.dirty_files += 1
    return status


def inspect_repo(repo: Path, *, flag_no_upstream: bool = True,
                 flag_ahead_behind: bool = True) -> RepoStatus:
    status = RepoStatus(path=str(repo), name=repo.name,
                        flag_no_upstream=flag_no_upstream,
                        flag_ahead_behind=flag_ahead_behind)
    try:
        # Bare layout is recognisable from disk; no git call needed.
        status.bare = not (repo / ".git").exists() and _is_bare_repo(repo)

        if status.bare:
            head = _git(repo, "symbolic-ref", "--short", "-q", "HEAD")
            if head.returncode == 0 and head.stdout.strip():
                status.branch = head.stdout.strip()
            else:
                # Detached bare HEAD is a raw sha; anything else is a
                # broken HEAD and must surface, not read as "detached".
                try:
                    raw = _read_bounded(repo / "HEAD").strip()
                except OSError:
                    raw = ""
                if re.fullmatch(r"[0-9a-f]{40,64}", raw):
                    status.detached = True
                else:
                    status.error = (_first_line(head.stderr)
                                    or "invalid HEAD in bare repo")
                    return status
            status.has_upstream = True  # bare repos are the upstream
        else:
            # Explicit untracked mode: a user config of
            # status.showUntrackedFiles=no must not hide untracked files.
            proc = _git(repo, "status", "--porcelain=v1", "-b",
                        "--untracked-files=normal")
            if proc.returncode != 0:
                status.error = _first_line(proc.stderr) or "git status failed"
                return status
            parse_status_porcelain(proc.stdout, status)

            status.operation = _operation_in_progress(repo)
            status.stash_count = _stash_count(repo)

        log_args = ("log", "-1", "--all", "--format=%ct%x00%s") if status.bare else ("log", "-1", "--format=%ct%x00%s")
        log = _git(repo, *log_args)
        if log.returncode != 0:
            # Empty working tree: status already succeeded and HEAD is
            # unborn, so log failing is expected. Any other failure
            # (corrupt/missing objects, bad bare refs) is an error row,
            # never a silently clean repo.
            empty = (not status.bare and status.branch is not None
                     and _is_unborn_head(repo))
            if not empty:
                status.error = _first_line(log.stderr) or "git log failed"
                return status
        if log.returncode == 0 and log.stdout.strip():
            ts, _, subject = log.stdout.strip().partition("\x00")
            try:
                status.last_commit_unix = int(ts)
            except ValueError:
                pass
            status.last_commit_subject = subject[:80] or None
    except subprocess.TimeoutExpired:
        status.error = "git timed out (30s)"
    except FileNotFoundError:
        status.error = "git not found on PATH"
    except (OSError, ValueError) as exc:  # incl. decode errors on odd paths
        status.error = str(exc)[:120]
    return status


def _is_unborn_head(repo: Path) -> bool:
    """True when HEAD points at a branch with no commits yet."""
    proc = _git(repo, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    return proc.returncode != 0 and _git(
        repo, "symbolic-ref", "-q", "HEAD").returncode == 0


def _git_dir(repo: Path) -> Path:
    """Per-worktree git dir, resolving the .git file of linked worktrees."""
    git_dir = repo / ".git"
    if git_dir.is_file():
        try:
            text = _read_bounded(git_dir).strip()
        except OSError:
            return git_dir
        if not text.startswith("gitdir:"):
            return git_dir
        target = Path(text.removeprefix("gitdir:").strip())
        git_dir = target if target.is_absolute() else (repo / target).resolve()
    return git_dir


def _common_git_dir(repo: Path) -> Path:
    """Shared git dir (refs/stash live here, not in a worktree's own dir)."""
    git_dir = _git_dir(repo)
    commondir = git_dir / "commondir"
    if commondir.is_file():
        try:
            common = Path(_read_bounded(commondir).strip())
        except OSError:
            common = Path(".")
        git_dir = common if common.is_absolute() else (git_dir / common).resolve()
    return git_dir


# Marker files git leaves in the per-worktree git dir mid-operation.
_OPERATIONS = (
    ("rebase", ("rebase-merge", "rebase-apply")),
    ("merge", ("MERGE_HEAD",)),
    ("cherry-pick", ("CHERRY_PICK_HEAD",)),
    ("revert", ("REVERT_HEAD",)),
    ("bisect", ("BISECT_LOG",)),
)


def _operation_in_progress(repo: Path) -> str | None:
    git_dir = _git_dir(repo)
    for name, markers in _OPERATIONS:
        if any((git_dir / marker).exists() for marker in markers):
            return name
    return None


def _stash_ref_exists(git_dir: Path) -> bool:
    if (git_dir / "refs" / "stash").is_file():
        return True
    packed = git_dir / "packed-refs"
    try:
        scanned = 0
        tail = ""
        with packed.open("rb") as fh:
            while scanned < _MAX_PACKED_REFS_SCAN:
                chunk = fh.read(65536)
                if not chunk:
                    break
                scanned += len(chunk)
                text = tail + chunk.decode("utf-8", errors="replace")
                if " refs/stash" in text:
                    return True
                tail = text[-32:]
    except OSError:
        return False
    return False


def _stash_count(repo: Path) -> int:
    """Count stash entries; the ref is authoritative, not the reflog.

    A leftover reflog with no refs/stash (stash cleared/expired) is a
    phantom -- it must not flag a repo forever. When the ref exists,
    count reflog lines by streaming (bounded memory); if reflogs are
    disabled/expired, fall back to `git stash list`.
    """
    git_dir = _common_git_dir(repo)
    if not _stash_ref_exists(git_dir):
        return 0
    reflog = git_dir / "logs" / "refs" / "stash"
    try:
        count = 0
        with reflog.open("rb") as fh:
            for line in fh:
                if line.strip():
                    count += 1
        if count:
            return count
    except OSError:
        pass
    try:
        proc = _git(repo, "stash", "list")
    except (OSError, subprocess.TimeoutExpired):
        return 1  # ref exists, so at least one stash
    if proc.returncode != 0:
        return 1
    return max(1, len([l for l in proc.stdout.splitlines() if l.strip()]))


def _first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return lines[0][:120] if lines else ""


MAX_JOBS = 64


def scan(roots: list[Path], max_depth: int = 4, *,
         jobs: int = 8, flag_no_upstream: bool = True,
         flag_ahead_behind: bool = True,
         nested: bool = False,
         errors: list[str] | None = None) -> list[RepoStatus]:
    """Inspect every repo under roots, in parallel, order preserved.

    One broken repo never sinks the scan: unexpected inspection errors
    become that repo's ``error`` row. ``jobs`` is capped at MAX_JOBS so a
    typo cannot spawn thousands of threads/processes.
    """
    repos = find_repos(roots, max_depth=max_depth, nested=nested,
                       errors=errors)
    if not repos:
        return []

    def safe(path: Path) -> RepoStatus:
        try:
            return inspect_repo(path, flag_no_upstream=flag_no_upstream,
                                flag_ahead_behind=flag_ahead_behind)
        except Exception as exc:  # last-resort isolation per repo
            return RepoStatus(path=str(path), name=path.name,
                              error=f"{type(exc).__name__}: {exc}"[:120],
                              flag_no_upstream=flag_no_upstream,
                              flag_ahead_behind=flag_ahead_behind)

    workers = max(1, min(jobs, MAX_JOBS, len(repos)))
    if workers == 1:
        return [safe(p) for p in repos]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(safe, repos))


def human_age(unix_ts: int | None, now: int | None = None) -> str:
    if unix_ts is None:
        return "no commits"
    seconds = max(0, (now or int(time.time())) - unix_ts)
    for unit, size in (("y", 365 * 86400), ("mo", 30 * 86400), ("w", 7 * 86400),
                       ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return "just now"
