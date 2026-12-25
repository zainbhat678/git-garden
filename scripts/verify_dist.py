#!/usr/bin/env python3
"""Verify built distributions actually install and run.

For the wheel AND the sdist in dist/: create a clean venv, install
only that artifact, then run the installed `git-garden` entry point
(--version, plus a real --json scan of a fixture repo). Building is
not enough -- this catches missing package data, broken entry points
and sdist file omissions before a release does.

    python -m build && python scripts/verify_dist.py [dist-dir]

Used by CI's packaging job on Ubuntu/macOS/Windows; stdlib only.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(f"FAILED ({proc.returncode}): {' '.join(cmd)}")
    return proc


def entry_point(venv_dir: Path) -> Path:
    scripts = venv_dir / ("Scripts" if sys.platform == "win32" else "bin")
    exe = scripts / ("git-garden.exe" if sys.platform == "win32"
                     else "git-garden")
    if not exe.exists():
        raise SystemExit(f"entry point missing after install: {exe}")
    return exe


def verify_artifact(artifact: Path, fixture: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="git-garden-verify-") as td:
        venv_dir = Path(td) / "venv"
        venv.create(venv_dir, with_pip=True)
        python = venv_dir / ("Scripts" if sys.platform == "win32"
                             else "bin") / (
            "python.exe" if sys.platform == "win32" else "python")
        run([str(python), "-m", "pip", "install", "--quiet",
             "--disable-pip-version-check", str(artifact)])
        exe = entry_point(venv_dir)
        version = run([str(exe), "--version"]).stdout.strip()
        assert version.startswith("git-garden "), version
        out = run([str(exe), str(fixture), "--json"]).stdout
        data = json.loads(out)
        assert data["schema_version"] == 1, data
        assert data["summary"] == {"total": 1, "need_attention": 1}, data
        repo = data["repos"][0]
        assert repo["name"] == "fixture" and repo["untracked_files"] == 1, repo
        print(f"OK {artifact.name}: {version}, scan verified")


def main(argv: list[str]) -> int:
    dist = Path(argv[1]) if len(argv) > 1 else Path("dist")
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(
            f"expected exactly one wheel and one sdist in {dist}, "
            f"found wheels={[w.name for w in wheels]} "
            f"sdists={[s.name for s in sdists]}")
    with tempfile.TemporaryDirectory(prefix="git-garden-fixture-") as td:
        fixture = Path(td) / "fixture"
        fixture.mkdir()
        run(["git", "init", "-q", "-b", "main", str(fixture)])
        run(["git", "-C", str(fixture), "config", "user.email", "v@e.c"])
        run(["git", "-C", str(fixture), "config", "user.name", "Verify"])
        (fixture / "README.md").write_text("hi\n")
        run(["git", "-C", str(fixture), "add", "."])
        run(["git", "-C", str(fixture), "commit", "-qm", "init"])
        (fixture / "untracked.txt").write_text("new\n")
        for artifact in (wheels[0], sdists[0]):
            verify_artifact(artifact.resolve(), Path(td))
    print("All distributions verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
