"""Core scanning logic. Stdlib only; shells out to the user's git.

Read-only guarantee: every git invocation runs with
``--no-optional-locks`` and ``GIT_OPTIONAL_LOCKS=0`` so git never
refreshes/writes the index, and ``GIT_TERMINAL_PROMPT=0`` so it can
never block waiting for credentials. No network commands are run.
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

_GIT_ENV = {
    **os.environ,
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    # Porcelain output is locale-stable, but error text is not; pin it.
    "LC_ALL": "C",
}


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
    last_commit_unix: int | None = None
    last_commit_subject: str | None = None
    error: str | None = None
    # Set by scan(): when False, a branch with no upstream is not flagged
    # (for intentionally local-only repos). Not part of the JSON schema.
    flag_no_upstream: bool = True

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
            or self.ahead
            or self.behind
            or self.upstream_gone
            or self.no_upstream
            or self.stash_count
        )

    @property
    def reasons(self) -> list[str]:
        out: list[str] = []
        if self.error:
            out.append(f"error: {self.error}")
        if self.detached:
            out.append("detached HEAD")
        if self.conflicted_files:
            out.append(f"{self.conflicted_files} conflicted")
        if self.dirty_files:
            out.append(f"{self.dirty_files} modified")
        if self.untracked_files:
            out.append(f"{self.untracked_files} untracked")
        if self.ahead:
            out.append(f"{self.ahead} unpushed")
        if self.behind:
            out.append(f"{self.behind} behind upstream")
        if self.upstream_gone:
            out.append("upstream gone")
        elif self.no_upstream:
            out.append("no upstream (never pushed?)")
        if self.stash_count:
            noun = "stash" if self.stash_count == 1 else "stashes"
            out.append(f"{self.stash_count} {noun}")
        return out

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("flag_no_upstream", None)
        d["needs_attention"] = self.needs_attention
        d["reasons"] = self.reasons
        return d


def _is_bare_repo(path: Path) -> bool:
    return (
        (path / "HEAD").is_file()
        and (path / "objects").is_dir()
        and (path / "refs").is_dir()
    )


def find_repos(roots: list[Path], max_depth: int = 4) -> list[Path]:
    """Find working trees (and bare repos) under roots.

    A repo is a directory containing ``.git`` (directory, or file for
    worktrees/submodules), or a bare repo layout (HEAD + objects + refs).
    Symlinked directories are not followed, repo interiors are not
    descended into (submodules excluded), and overlapping roots are
    de-duplicated. ``max_depth=0`` checks only the roots themselves.
    """
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        root = root.expanduser()
        if not root.is_dir():
            continue
        candidates: list[Path] = []
        if (root / ".git").exists() or _is_bare_repo(root):
            candidates = [root]
        elif max_depth > 0:
            for dirpath, dirnames, _ in os.walk(root):  # followlinks=False
                here = Path(dirpath)
                depth = len(here.relative_to(root).parts)
                if (here / ".git").exists() or _is_bare_repo(here):
                    candidates.append(here)
                    dirnames[:] = []  # don't descend into a repo
                    continue
                if depth >= max_depth:
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for c in candidates:
            resolved = c.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(c)
    return sorted(found, key=lambda p: str(p).casefold())


def _git(repo: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True, text=True, timeout=timeout, env=_GIT_ENV,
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
            if header.startswith("HEAD"):
                status.detached = True
                status.branch = None
                continue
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


def inspect_repo(repo: Path, *, flag_no_upstream: bool = True) -> RepoStatus:
    status = RepoStatus(path=str(repo), name=repo.name,
                        flag_no_upstream=flag_no_upstream)
    try:
        # Bare layout is recognisable from disk; no git call needed.
        status.bare = not (repo / ".git").exists() and _is_bare_repo(repo)

        if status.bare:
            head = _git(repo, "symbolic-ref", "--short", "-q", "HEAD")
            status.branch = head.stdout.strip() or None
            status.detached = status.branch is None
            status.has_upstream = True  # bare repos are the upstream
        else:
            proc = _git(repo, "status", "--porcelain=v1", "-b")
            if proc.returncode != 0:
                status.error = _first_line(proc.stderr) or "git status failed"
                return status
            parse_status_porcelain(proc.stdout, status)

            status.stash_count = _stash_count(repo)

        log_args = ("log", "-1", "--all", "--format=%ct%x00%s") if status.bare else ("log", "-1", "--format=%ct%x00%s")
        log = _git(repo, *log_args)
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
    except OSError as exc:
        status.error = str(exc)[:120]
    return status


def _stash_count(repo: Path) -> int:
    """Count stash entries from the reflog file; avoids a git call.

    Handles worktrees, where .git is a file pointing at the real git dir,
    whose `commondir` holds the shared refs.
    """
    git_dir = repo / ".git"
    if git_dir.is_file():
        try:
            text = git_dir.read_text(errors="replace").strip()
        except OSError:
            return 0
        if not text.startswith("gitdir:"):
            return 0
        git_dir = Path(text.removeprefix("gitdir:").strip())
        if not git_dir.is_absolute():
            git_dir = (repo / git_dir).resolve()
        commondir = git_dir / "commondir"
        if commondir.is_file():
            try:
                common = Path(commondir.read_text(errors="replace").strip())
            except OSError:
                common = Path(".")
            git_dir = common if common.is_absolute() else (git_dir / common).resolve()
    reflog = git_dir / "logs" / "refs" / "stash"
    try:
        return sum(1 for l in reflog.read_text(errors="replace").splitlines()
                   if l.strip())
    except OSError:
        return 0


def _first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return lines[0][:120] if lines else ""


def scan(roots: list[Path], max_depth: int = 4, *,
         jobs: int = 8, flag_no_upstream: bool = True) -> list[RepoStatus]:
    """Inspect every repo under roots, in parallel, order preserved."""
    repos = find_repos(roots, max_depth=max_depth)
    if not repos:
        return []
    workers = max(1, min(jobs, len(repos)))
    if workers == 1:
        return [inspect_repo(p, flag_no_upstream=flag_no_upstream)
                for p in repos]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(
            lambda p: inspect_repo(p, flag_no_upstream=flag_no_upstream),
            repos))


def human_age(unix_ts: int | None, now: int | None = None) -> str:
    if unix_ts is None:
        return "no commits"
    seconds = max(0, (now or int(time.time())) - unix_ts)
    for unit, size in (("y", 365 * 86400), ("mo", 30 * 86400), ("w", 7 * 86400),
                       ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return "just now"
