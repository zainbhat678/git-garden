#!/usr/bin/env python3
"""Large-scale scan benchmark: verify the "60 repos in ~2s" claim.

Creates N throwaway repos (half clean with an upstream, half dirty /
unpushed / stashed, so inspection does real work), then times
``scan()`` sequentially and in parallel. Correctness is asserted --
a fast wrong answer fails the benchmark.

    python benchmarks/bench_scan.py                 # 60 repos
    python benchmarks/bench_scan.py --repos 200 --repeat 3
    python benchmarks/bench_scan.py --keep          # keep the fixture

Fixture creation is reported separately and is NOT part of the timing.
"""
from __future__ import annotations

import argparse
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden.core import scan  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


def make_fixture(root: Path, count: int) -> dict:
    """count repos under root; returns expected attention tally."""
    expected_attention = 0
    for i in range(count):
        repo = root / f"group-{i % 6}" / f"repo-{i:03d}"
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)],
                       check=True, capture_output=True)
        _git(repo, "config", "user.email", "bench@example.com")
        _git(repo, "config", "user.name", "Bench")
        (repo / "README.md").write_text(f"repo {i}\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "init")
        bare = root / "remotes" / f"repo-{i:03d}.git"
        bare.parent.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main",
                        str(bare)], check=True, capture_output=True)
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "-q", "-u", "origin", "main")
        kind = i % 4
        if kind == 1:      # dirty + untracked
            (repo / "README.md").write_text("changed\n")
            (repo / "new.txt").write_text("new\n")
            expected_attention += 1
        elif kind == 2:    # unpushed commit
            (repo / "b.txt").write_text("b\n")
            _git(repo, "add", ".")
            _git(repo, "commit", "-qm", "second")
            expected_attention += 1
        elif kind == 3:    # stash
            (repo / "README.md").write_text("wip\n")
            _git(repo, "stash", "-q")
            expected_attention += 1
    # Bare remotes are repos too, and they are all clean.
    return {"total": count * 2, "need_attention": expected_attention}


def time_scan(root: Path, jobs: int, repeat: int, expected: dict) -> float:
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        statuses = scan([root], jobs=jobs)
        times.append(time.perf_counter() - start)
        assert len(statuses) == expected["total"], (
            f"found {len(statuses)} repos, expected {expected['total']}")
        attention = sum(1 for s in statuses if s.needs_attention)
        assert attention == expected["need_attention"], (
            f"{attention} need attention, "
            f"expected {expected['need_attention']}")
        assert not any(s.error for s in statuses), "scan produced errors"
    return statistics.median(times)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repos", type=int, default=60,
                   help="working repos to create (default: 60, plus as "
                        "many bare remotes)")
    p.add_argument("--repeat", type=int, default=3,
                   help="timed runs per mode, median reported")
    p.add_argument("--jobs", type=int, default=8, help="parallel workers")
    p.add_argument("--keep", action="store_true",
                   help="keep the fixture directory and print its path")
    args = p.parse_args(argv)
    if args.repos < 1 or args.repeat < 1:
        p.error("--repos and --repeat must be >= 1")

    tmp = tempfile.TemporaryDirectory(prefix="git-garden-bench-")
    root = Path(tmp.name)
    try:
        start = time.perf_counter()
        expected = make_fixture(root, args.repos)
        setup = time.perf_counter() - start
        print(f"fixture: {args.repos} working repos + {args.repos} bare "
              f"remotes, {expected['need_attention']} need attention "
              f"(created in {setup:.1f}s, not timed)")
        for jobs in (1, args.jobs):
            median = time_scan(root, jobs, args.repeat, expected)
            per = median / expected["total"] * 1000
            print(f"jobs={jobs:<3} median {median:6.2f}s for "
                  f"{expected['total']} repos ({per:.1f} ms/repo) "
                  f"over {args.repeat} runs")
        if args.keep:
            print(f"fixture kept at {root}")
            tmp = None  # type: ignore[assignment]
    finally:
        if tmp is not None:
            tmp.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
