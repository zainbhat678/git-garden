"""Command-line interface for git-garden."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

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
    p.add_argument("--jobs", type=int, default=8, metavar="N",
                   help=f"repos to inspect in parallel (default: 8, max: {MAX_JOBS})")
    p.add_argument("--no-color", action="store_true",
                   help="disable colour (also honours NO_COLOR)")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")
    p.add_argument("--check", action="store_true",
                   help="exit 1 if any repo needs attention (for scripts/CI)")
    p.add_argument("--version", action="version", version=f"git-garden {__version__}")
    return p


def _display_names(statuses: list[RepoStatus], full_paths: bool) -> list[str]:
    if full_paths:
        return [s.path for s in statuses]
    counts: dict[str, int] = {}
    for s in statuses:
        counts[s.name] = counts.get(s.name, 0) + 1
    names = []
    for s in statuses:
        if counts[s.name] > 1:  # disambiguate duplicate repo names
            parent = Path(s.path).parent.name
            names.append(f"{parent}/{s.name}" if parent else s.name)
        else:
            names.append(s.name)
    return names


def sort_statuses(statuses: list[RepoStatus], mode: str) -> list[RepoStatus]:
    if mode == "name":
        return sorted(statuses, key=lambda s: s.name.casefold())
    if mode == "recent":
        return sorted(statuses,
                      key=lambda s: s.last_commit_unix or 0, reverse=True)
    # attention first, then most recently touched
    return sorted(statuses,
                  key=lambda s: (not s.needs_attention,
                                 -(s.last_commit_unix or 0)))


def render_table(statuses: list[RepoStatus], *, total: int | None = None,
                 color: bool = False, full_paths: bool = False) -> str:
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
    widths = [max(2, max(len(r[i]) for r in rows)) if i == 0 else max(len(r[i]) for r in rows) for i in range(4)]
    lines = []
    for mark, name, branch, age, detail in rows:
        cells = [f"{mark:<{widths[0]}}", f"{name:<{widths[1]}}",
                 f"{branch:<{widths[2]}}", f"{age:<{widths[3]}}", detail]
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.depth < 0:
        parser.error("--depth must be >= 0")
    if args.jobs < 1:
        parser.error("--jobs must be >= 1")
    if args.jobs > MAX_JOBS:
        parser.error(f"--jobs must be <= {MAX_JOBS}")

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
             flag_no_upstream=not args.local_ok, nested=args.nested,
             errors=warnings),
        args.sort)
    for warning in warnings:  # stderr: never pollutes --json on stdout
        print(f"git-garden: warning: {warning}", file=sys.stderr)
    shown = [s for s in statuses if s.needs_attention] if args.attention else statuses

    if args.json:
        print(json.dumps({
            "repos": [s.to_dict() for s in shown],
            "summary": {
                "total": len(statuses),
                "need_attention": sum(1 for s in statuses if s.needs_attention),
            },
        }, indent=2))
    else:
        color = color_enabled(no_color=args.no_color)
        print(render_table(shown, total=len(statuses), color=color,
                           full_paths=args.paths))
    if args.check and any(s.needs_attention for s in statuses):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
