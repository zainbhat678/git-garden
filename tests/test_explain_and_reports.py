"""Principles: zero-friction scan, health explains why, automation
reports (JSON / Markdown / CI exit codes)."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden.cli import main, render_markdown, render_table
from git_garden.core import RepoStatus
from test_git_garden import make_repo


def needy(**kw):
    base = dict(branch="main", has_upstream=True, last_commit_unix=1)
    base.update(kw)
    return RepoStatus("/code/api", "api", **base)


def test_explanations_cover_every_reason():
    s = needy(detached=True, conflicted_files=1, dirty_files=2,
              untracked_files=1, ahead=3, behind=1, stash_count=2,
              operation="rebase")
    whys = " ".join(w for w, _ in s.explanations())
    for fragment in ("rebase", "detached", "conflict", "uncommitted",
                     "untracked", "only on this machine", "upstream has",
                     "stash"):
        assert fragment in whys
    assert all(nxt for _, nxt in s.explanations())  # every why has a next


def test_explanations_no_upstream_and_gone():
    assert "never have been pushed" in needy(
        has_upstream=False).explanations()[0][0]
    assert "deleted on the remote" in needy(
        upstream_gone=True).explanations()[0][0]
    assert needy().explanations() == []  # clean repo explains nothing


def test_render_table_explain():
    out = render_table([needy(ahead=2)], explain=True)
    assert "Why, and what to do next:" in out
    assert "git push" in out
    assert "Why" not in render_table([needy(ahead=2)])


def test_markdown_report_and_explain():
    out = render_markdown([needy(ahead=1), RepoStatus(
        "/code/web", "web", branch="main", has_upstream=True,
        last_commit_unix=1)], explain=True)
    assert out.startswith("## 🌱 git-garden")
    assert "**2 repos, 1 needs attention.**" in out
    assert "| ⚠️ | `api` |" in out and "| ✅ | `web` |" in out
    assert "### Why, and what to do next" in out and "git push" in out


def test_markdown_escapes_pipes():
    s = RepoStatus("/code/a|b", "a|b", branch="feat|x", dirty_files=1,
                   last_commit_unix=1)
    out = render_markdown([s])
    assert "a\\|b" in out and "feat\\|x" in out


def test_cli_format_markdown_and_json_alias(tmp_path, capsys):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "x.txt").write_text("x\n")
    assert main([str(tmp_path), "--format", "markdown", "--explain",
                 "--check"]) == 1  # report + CI gate in one run
    out = capsys.readouterr().out
    assert "git-garden" in out and "untracked" in out
    assert main([str(tmp_path), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == 1
    try:
        main([str(tmp_path), "--json", "--format", "markdown"])
        raise AssertionError("conflicting formats accepted")
    except SystemExit as exc:
        assert exc.code == 2
    capsys.readouterr()


def test_python_m_git_garden_zero_friction(tmp_path):
    make_repo(tmp_path / "r", upstream=True)
    import os
    env = {**os.environ,
           "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "git_garden", str(tmp_path), "--json"],
        capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["summary"]["total"] == 2


def test_benchmark_script_smoke(tmp_path):
    script = Path(__file__).resolve().parents[1] / "benchmarks" / "bench_scan.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--repos", "4", "--repeat", "1"],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "jobs=1" in proc.stdout and "8 repos" in proc.stdout
