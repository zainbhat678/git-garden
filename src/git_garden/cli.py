"""Command-line interface for git-garden."""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import __version__
from .core import MAX_JOBS, RepoStatus, human_age, scan

_GREEN, _YELLOW, _BOLD, _DIM, _RESET = "\033[32m", "\033[33m", "\033[1m", "\033[2m", "\033[0m"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="git-garden",
        description="Tend every local Git repo at once: dirty, unpushed, "
                    "behind, stashed, detached. Read-only, no network.",
    )
    p.add_argument("roots", nargs="*", default=["."],
                   help="folders to scan (default: current folder)")
    p.add_argument("--depth", type=int, default=4, metavar="N",
                   help="how deep to search for repos (default: 4, 0 = roots only)")
    p.add_argument("--attention", action="store_true",
                   help="only show repos that need attention")
    p.add_argument("--sort", choices=("attention", "name", "recent"),
                   default="attention",
                   help="row order (default: attention first)")
    p.add_argument("--paths", action="store_true",
                   help="show full paths instead of repo names")
    p.add_argument("--nested", action="store_true",
                   help="also find repos nested inside other repos "
                        "(default: repo interiors are not searched)")
    p.add_argument("--local-ok", action="store_true",
                   help="don't flag branches with no upstream "
                        "(intentionally local-only repos)")
    p.add_argument("--ignore-ahead-behind", action="store_true",
                   help="report ahead/behind counts but don't flag them "
                        "(tracking refs may be stale; no fetch is done)")
    p.add_argument("--jobs", type=int, default=8, metavar="N",
                   help=f"repos to inspect in parallel (default: 8, max: {MAX_JOBS})")
    p.add_argument("--no-color", action="store_true",
                   help="disable colour (also honours NO_COLOR)")
    p.add_argument("--json", action="store_true",
                   help="machine-readable JSON output (alias for --format json)")
    p.add_argument("--format", choices=("text", "json", "markdown"),
                   default=None,
                   help="output format (default: text; markdown suits CI "
                        "job summaries and reports)")
    p.add_argument("--explain", action="store_true",
                   help="explain why each repo needs attention and the "
                        "suggested next step (advice only, nothing is changed)")
    p.add_argument("--check", action="store_true",
                   help="exit 1 if any repo needs attention (for scripts/CI)")
    p.add_argument("--version", action="version", version=f"git-garden {__version__}")
    return p


def _path_parts(path: str) -> list[str]:
    """Path components for display, on either OS's path syntax.

    Windows paths (``C:\\work\\api``, UNC ``\\\\srv\\share\\api``) must
    disambiguate correctly even when the table is rendered/tested on
    POSIX, and vice versa. The root/drive is kept as a component so
    ``/work/api`` and ``work/api`` (or ``C:`` vs ``D:``) still differ.
    """
    windows = "\\" in path or (len(path) > 1 and path[1] == ":")
    parts = list((PureWindowsPath if windows else PurePosixPath)(path).parts)
    cleaned = []
    for part in parts:
        part = part.replace("\\", "/").rstrip("/")
        cleaned.append(part if part else "/")  # POSIX root
    return cleaned or [path]


def _display_names(statuses: list[RepoStatus], full_paths: bool) -> list[str]:
    """Shortest unique suffix of each path: name, parent/name, ...

    Two repos can share parent *and* name (``a/work/api`` vs
    ``b/work/api``), so keep prepending ancestors until every label is
    unique. Comparison is case-insensitive: Windows/macOS filesystems
    usually are, and ``Api`` next to ``api`` is ambiguous anywhere.
    """
    if full_paths:
        return [s.path for s in statuses]
    parts = [_path_parts(s.path) for s in statuses]
    depths = [1] * len(statuses)

    def label(i: int) -> str:
        suffix = parts[i][-depths[i]:]
        if suffix and suffix[0] == "/":
            return "/" + "/".join(suffix[1:])
        return "/".join(suffix)

    while True:
        labels = [label(i) for i in range(len(statuses))]
        counts: dict[str, int] = {}
        for text in labels:
            counts[text.casefold()] = counts.get(text.casefold(), 0) + 1
        grew = False
        for i, text in enumerate(labels):
            if counts[text.casefold()] > 1 and depths[i] < len(parts[i]):
                depths[i] += 1
                grew = True
        if not grew:  # unique, or identical paths (scan de-dupes those)
            return labels


def sort_statuses(statuses: list[RepoStatus], mode: str) -> list[RepoStatus]:
    if mode == "name":
        return sorted(statuses,
                      key=lambda s: (s.name.casefold(), s.path.casefold()))
    if mode == "recent":
        return sorted(statuses,
                      key=lambda s: s.last_commit_unix or 0, reverse=True)
    # attention first, then most recently touched
    return sorted(statuses,
                  key=lambda s: (not s.needs_attention,
                                 -(s.last_commit_unix or 0)))


def _display_width(text: str) -> int:
    """Terminal cell width: CJK/wide chars count 2, combining marks 0."""
    return sum(0 if unicodedata.combining(ch)
               else 2 if unicodedata.east_asian_width(ch) in "WF"
               else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def render_table(statuses: list[RepoStatus], *, total: int | None = None,
                 color: bool = False, full_paths: bool = False,
                 explain: bool = False) -> str:
    total = len(statuses) if total is None else total
    if total == 0:
        return "No Git repositories found."
    if not statuses:
        noun = "repo is" if total == 1 else "repos are"
        return f"All {total} {noun} clean. 🌱"
    names = _display_names(statuses, full_paths)
    rows = []
    for s, name in zip(statuses, names):
        mark = "!" if s.needs_attention else "ok"
        branch = s.branch or ("(detached)" if s.detached else "-")
        if s.bare:
            branch += " (bare)"
        detail = ", ".join(s.reasons) if s.reasons else "clean"
        rows.append((mark, name, branch, human_age(s.last_commit_unix), detail))
    widths = [max(2, max(_display_width(r[i]) for r in rows)) if i == 0
              else max(_display_width(r[i]) for r in rows) for i in range(4)]
    lines = []
    for mark, name, branch, age, detail in rows:
        cells = [_pad(mark, widths[0]), _pad(name, widths[1]),
                 _pad(branch, widths[2]), _pad(age, widths[3]), detail]
        if color:
            cells[0] = (_YELLOW if mark == "!" else _GREEN) + cells[0] + _RESET
            cells[1] = _BOLD + cells[1] + _RESET
            cells[3] = _DIM + cells[3] + _RESET
        lines.append("  ".join(cells).rstrip())
    attention = sum(1 for s in statuses if s.needs_attention)
    noun = "repo" if total == 1 else "repos"
    verb = "needs" if attention == 1 else "need"
    lines.append("")
    lines.append(f"{total} {noun}, {attention} {verb} attention.")
    if explain:
        needy = [(s, n) for s, n in zip(statuses, names)
                 if s.needs_attention]
        if needy:
            lines.append("")
            lines.append("Why, and what to do next:")
            for s, name in needy:
                lines.append(f"  {name} ({s.path})")
                for why, nxt in s.explanations():
                    lines.append(f"    - {why} -> {nxt}")
    return "\n".join(lines)


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(statuses: list[RepoStatus], *, total: int | None = None,
                    full_paths: bool = False, explain: bool = False) -> str:
    """Markdown report for CI job summaries / PR comments / files."""
    total = len(statuses) if total is None else total
    attention = sum(1 for s in statuses if s.needs_attention)
    lines = ["## 🌱 git-garden", ""]
    if total == 0:
        lines.append("No Git repositories found.")
        return "\n".join(lines)
    noun = "repo" if total == 1 else "repos"
    verb = "needs" if attention == 1 else "need"
    lines.append(f"**{total} {noun}, {attention} {verb} attention.**")
    if statuses:
        names = _display_names(statuses, full_paths)
        lines += ["", "| | Repo | Branch | Last commit | Status |",
                  "|---|---|---|---|---|"]
        for s, name in zip(statuses, names):
            mark = "⚠️" if s.needs_attention else "✅"
            branch = s.branch or ("(detached)" if s.detached else "-")
            if s.bare:
                branch += " (bare)"
            detail = ", ".join(s.reasons) if s.reasons else "clean"
            lines.append(
                f"| {mark} | `{_md_escape(name)}` | {_md_escape(branch)} "
                f"| {human_age(s.last_commit_unix)} "
                f"| {_md_escape(detail)} |")
    if explain:
        needy = [s for s in statuses if s.needs_attention]
        if needy:
            lines += ["", "### Why, and what to do next", ""]
            names = _display_names(statuses, full_paths)
            for s, name in zip(statuses, names):
                if not s.needs_attention:
                    continue
                lines.append(f"- **`{_md_escape(name)}`** (`{s.path}`)")
                for why, nxt in s.explanations():
                    lines.append(f"  - {why} → {nxt}")
    return "\n".join(lines)


def color_enabled(*, no_color: bool = False, stream=None,
                  environ=None, platform: str | None = None) -> bool:
    """Colour only on a real terminal, honouring NO_COLOR / --no-color.

    On Windows, ANSI codes need virtual-terminal processing enabled
    (Windows Terminal does it itself; legacy conhost does not).
    """
    environ = os.environ if environ is None else environ
    stream = sys.stdout if stream is None else stream
    if no_color or "NO_COLOR" in environ:
        return False
    if not getattr(stream, "isatty", lambda: False)():
        return False
    if (platform or sys.platform) == "win32":
        return _enable_windows_vt()
    return True


def _enable_windows_vt() -> bool:
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _ensure_utf8_stdio() -> None:
    """Windows consoles often default to a legacy codepage (cp1252)
    that cannot encode emoji/Unicode branch or path names; printing
    would crash. Reconfigure to UTF-8 with replacement where possible.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.depth < 0:
        parser.error("--depth must be >= 0")
    if args.jobs < 1:
        parser.error("--jobs must be >= 1")
    if args.jobs > MAX_JOBS:
        parser.error(f"--jobs must be <= {MAX_JOBS}")
    fmt = args.format or ("json" if args.json else "text")
    if args.json and args.format not in (None, "json"):
        parser.error("--json conflicts with --format " + args.format)

    roots: list[Path] = []
    for raw in args.roots:
        path = Path(raw).expanduser()
        if path.is_dir():
            roots.append(path)
        else:
            print(f"git-garden: not a folder: {raw}", file=sys.stderr)
    if not roots:
        return 2

    warnings: list[str] = []
    statuses = sort_statuses(
        scan(roots, max_depth=args.depth, jobs=args.jobs,
             flag_no_upstream=not args.local_ok,
             flag_ahead_behind=not args.ignore_ahead_behind,
             nested=args.nested,
             errors=warnings),
        args.sort)
    for warning in warnings:  # stderr: never pollutes --json on stdout
        print(f"git-garden: warning: {warning}", file=sys.stderr)
    shown = [s for s in statuses if s.needs_attention] if args.attention else statuses

    if fmt == "json":
        # --paths / --explain / warnings apply to JSON too, not just
        # text: display_name is the full path with --paths, else the
        # disambiguated label; explanations populate with --explain.
        for s, name in zip(shown, _display_names(shown, args.paths)):
            s.display_name = name
        print(json.dumps({
            "schema_version": 1,
            "repos": [s.to_dict(explain=args.explain) for s in shown],
            "warnings": warnings,
            "summary": {
                "total": len(statuses),
                "need_attention": sum(1 for s in statuses if s.needs_attention),
            },
        }, indent=2, ensure_ascii=False))
    elif fmt == "markdown":
        print(render_markdown(shown, total=len(statuses),
                              full_paths=args.paths, explain=args.explain))
    else:
        color = color_enabled(no_color=args.no_color)
        print(render_table(shown, total=len(statuses), color=color,
                           full_paths=args.paths, explain=args.explain))
    if args.check and any(s.needs_attention for s in statuses):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
