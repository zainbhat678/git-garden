"""Helium P1/P2 regressions: fsmonitor safety, Windows Unicode,
HEAD-named branches, phantom stashes, bare errors, bisect advice,
bounded .git reads, ahead/behind flag, JSON explain/paths/warnings."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden import cli
from git_garden.cli import main, render_table
from git_garden.core import RepoStatus, inspect_repo, parse_status_porcelain
from test_git_garden import git, make_repo


def test_fsmonitor_hook_never_executes(tmp_path):
    repo = make_repo(tmp_path / "r")
    marker = tmp_path / "pwned"
    hook = tmp_path / "hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    git(repo, "config", "core.untrackedCache", "true")
    s = inspect_repo(repo)
    assert not s.error
    assert not marker.exists(), "repo-configured fsmonitor must not run"


def test_git_command_disables_execution_config(monkeypatch, tmp_path):
    repo = make_repo(tmp_path / "r")
    cmds = []
    real_run = subprocess.run

    def spy(cmd, **kw):
        cmds.append(cmd)
        return real_run(cmd, **kw)

    monkeypatch.setattr("git_garden.core.subprocess.run", spy)
    inspect_repo(repo)
    flat = [" ".join(c) for c in cmds]
    assert all("core.fsmonitor=false" in c for c in flat)
    assert all("core.alternateRefsCommand=" in c for c in flat)
    assert all("--no-pager" in c for c in flat)


def test_branch_named_head_is_not_detached():
    for header, branch in [
        ("## HEAD\n", "HEAD"),
        ("## HEAD...origin/HEAD [ahead 2]\n", "HEAD"),
        ("## HEAD-foo...origin/HEAD-foo\n", "HEAD-foo"),
        ("## HEAD (no branch)\n", None),
    ]:
        s = parse_status_porcelain(header, RepoStatus("p", "p"))
        assert s.branch == branch
        assert s.detached is (branch is None)
    s = parse_status_porcelain("## HEAD...origin/HEAD [ahead 2]\n",
                               RepoStatus("p", "p"))
    assert s.has_upstream and s.ahead == 2


def test_phantom_stash_reflog_without_ref(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "README.md").write_text("change\n")
    git(repo, "stash", "-q")
    assert inspect_repo(repo).stash_count == 1
    # Ref gone, reflog left behind: no phantom stash.
    reflog = repo / ".git" / "logs" / "refs" / "stash"
    saved = reflog.read_text()
    git(repo, "update-ref", "-d", "refs/stash")
    reflog.parent.mkdir(parents=True, exist_ok=True)
    reflog.write_text(saved)  # leftover reflog, ref gone
    assert inspect_repo(repo).stash_count == 0


def test_bare_corrupt_head_is_error_not_detached(tmp_path):
    bare = tmp_path / "bad.git"
    (bare / "objects").mkdir(parents=True)
    (bare / "refs").mkdir()
    (bare / "HEAD").write_text("0" * 40 + "\n")  # sha, object missing
    s = inspect_repo(bare)
    assert s.bare and s.error


def test_bare_empty_repo_is_clean(tmp_path):
    bare = tmp_path / "empty.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)],
                   check=True)
    s = inspect_repo(bare)
    assert s.bare and s.branch == "main" and not s.error
    assert not s.needs_attention


def test_bisect_advice_is_valid_git():
    s = RepoStatus("p", "p", operation="bisect", detached=True)
    text = " ".join(why + nxt for why, nxt in s.explanations())
    assert "git bisect reset" in text
    assert "bisect --continue" not in text
    assert "bisect --abort" not in text


def test_oversized_head_file_rejected(tmp_path):
    fake = tmp_path / "fake.git"
    (fake / "objects").mkdir(parents=True)
    (fake / "refs").mkdir()
    (fake / "HEAD").write_text("ref: refs/heads/main" + "x" * 100000)
    from git_garden.core import find_repos
    assert find_repos([tmp_path]) == []


def test_ignore_ahead_behind_flag(tmp_path, capsys):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "second")
    s = inspect_repo(repo)
    assert s.ahead == 1 and s.needs_attention
    s2 = inspect_repo(repo, flag_ahead_behind=False)
    assert s2.ahead == 1 and not s2.needs_attention
    assert "unpushed" not in " ".join(s2.reasons)
    assert main([str(tmp_path), "--ignore-ahead-behind", "--check"]) == 0
    capsys.readouterr()


def test_json_explain_paths_warnings(tmp_path, capsys):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "x.txt").write_text("x\n")
    # Unreadable dir -> warning (skipped as root, still checks shape).
    assert main([str(tmp_path), "--json", "--explain", "--paths"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert isinstance(data["warnings"], list)
    r = data["repos"][0]
    assert r["display_name"] == r["path"]  # --paths honoured in JSON
    assert r["explanations"], "--explain must populate JSON explanations"
    assert set(r["explanations"][0]) == {"why", "next_step"}
    # Without --explain: empty list, short display name.
    assert main([str(tmp_path), "--json"]) == 0
    r2 = json.loads(capsys.readouterr().out)["repos"][0]
    assert r2["explanations"] == [] and r2["display_name"] == "r"


def test_windows_unicode_stdio_reconfigured(monkeypatch):
    class FakeStream(io.TextIOWrapper):
        pass

    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "stderr", stream)
    cli._ensure_utf8_stdio()
    print("répo-☕ 🌱")  # would raise on cp1252
    stream.flush()
    assert "☕" in raw.getvalue().decode("utf-8")


def test_unicode_table_alignment():
    a = RepoStatus("/x/日本語repo", "日本語repo", branch="main",
                   has_upstream=True, last_commit_unix=1)
    b = RepoStatus("/x/plain", "plain", branch="main",
                   has_upstream=True, last_commit_unix=1)
    lines = render_table([a, b]).splitlines()
    # Branch column starts at same terminal cell in both rows.
    def cell(line):
        return cli._display_width(line[:line.index("main")])
    assert cell(lines[0]) == cell(lines[1])
