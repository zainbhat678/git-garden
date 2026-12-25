"""Hardening tests from external review: discovery/nesting, subprocess
errors, bare/worktrees, ahead/behind correctness, parallel isolation,
OS/encoding edges."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden import core
from git_garden.cli import color_enabled, main
from git_garden.core import find_repos, inspect_repo, scan
from test_git_garden import git, make_repo


# --- ahead / behind correctness (real remotes, diverged) -------------------

def test_behind_and_diverged_ahead_behind(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "r-remote.git"),
                    str(other)], check=True)
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "Test")
    (other / "c.txt").write_text("c\n")
    git(other, "add", ".")
    git(other, "commit", "-qm", "remote advance")
    git(other, "push", "-q")
    git(repo, "fetch", "-q")
    (s,) = [x for x in scan([tmp_path]) if x.name == "r"]
    assert (s.ahead, s.behind) == (0, 1)
    assert "1 behind upstream" in s.reasons
    # now diverge: local commit too
    (repo / "d.txt").write_text("d\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "local advance")
    (s,) = [x for x in scan([tmp_path]) if x.name == "r"]
    assert (s.ahead, s.behind) == (1, 1)


def test_untracked_not_hidden_by_user_config(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    git(repo, "config", "status.showUntrackedFiles", "no")
    (repo / "new.txt").write_text("x\n")
    assert inspect_repo(repo).untracked_files == 1


def test_inherited_git_env_does_not_hijack(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r", upstream=True)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere" / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "elsewhere"))
    s = inspect_repo(repo)
    assert not s.error and s.branch == "main"


# --- discovery / nesting ----------------------------------------------------

def test_nested_repo_only_with_flag(tmp_path):
    outer = make_repo(tmp_path / "outer", upstream=True)
    make_repo(outer / "inner")
    assert [p.name for p in find_repos([tmp_path])] == ["outer", "outer-remote.git"]
    names = {p.name for p in find_repos([tmp_path], nested=True)}
    assert names == {"outer", "outer-remote.git", "inner"}
    # root itself is a repo: nested still searches inside it
    assert {p.name for p in find_repos([outer], nested=True)} == {"outer", "inner"}


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privilege")
def test_symlink_to_repo_found_not_descended(tmp_path):
    real = make_repo(tmp_path / "elsewhere" / "real", upstream=True)
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(real, target_is_directory=True)
    (root / "loop").symlink_to(root, target_is_directory=True)
    assert [p.name for p in find_repos([root])] == ["link"]


def test_fake_bare_layout_rejected(tmp_path):
    fake = tmp_path / "fake"
    (fake / "objects").mkdir(parents=True)
    (fake / "refs").mkdir()
    (fake / "HEAD").write_text("not a git head\n")
    assert find_repos([tmp_path]) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_unreadable_dir_reported_not_silent(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root ignores permissions")
    make_repo(tmp_path / "visible")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    errors = []
    try:
        assert [p.name for p in find_repos([tmp_path], errors=errors)] == ["visible"]
        assert errors and "locked" in errors[0]
    finally:
        locked.chmod(0o755)


def test_depth_boundary(tmp_path):
    make_repo(tmp_path / "a" / "repo")  # repo at depth 2
    assert find_repos([tmp_path], max_depth=1) == []
    assert len(find_repos([tmp_path], max_depth=2)) == 1


# --- subprocess errors / isolation ------------------------------------------

def test_git_timeout_becomes_error_row(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=30)

    monkeypatch.setattr(core.subprocess, "run", boom)
    s = inspect_repo(repo)
    assert s.error and "timed out" in s.error and s.needs_attention


def test_git_missing_becomes_error_row(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r")

    def boom(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(core.subprocess, "run", boom)
    assert "not found" in inspect_repo(repo).error


def test_one_broken_repo_does_not_sink_parallel_scan(tmp_path, monkeypatch):
    make_repo(tmp_path / "good", upstream=True)
    make_repo(tmp_path / "bad")
    real = core.inspect_repo

    def flaky(path, **kw):
        if path.name == "bad":
            raise RuntimeError("kaboom")
        return real(path, **kw)

    monkeypatch.setattr(core, "inspect_repo", flaky)
    by_name = {s.name: s for s in scan([tmp_path], jobs=8)}
    assert by_name["bad"].error and "kaboom" in by_name["bad"].error
    assert not by_name["good"].needs_attention


def test_jobs_capped_and_validated(tmp_path, capsys):
    make_repo(tmp_path / "r", upstream=True)
    assert len(scan([tmp_path], jobs=100000)) == 2  # capped, no thread storm
    with pytest.raises(SystemExit):
        main([str(tmp_path), "--jobs", "100000"])
    capsys.readouterr()


def test_non_ascii_subject_and_filename(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "café-☕.txt").write_text("x\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "café ☕ commit")
    s = inspect_repo(repo)
    assert not s.error and "café" in (s.last_commit_subject or "")


def test_stash_count_without_reflog(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "README.md").write_text("wip\n")
    git(repo, "stash", "-q")
    reflog = repo / ".git" / "logs" / "refs" / "stash"
    reflog.unlink()  # simulate reflogs disabled/expired
    assert inspect_repo(repo).stash_count == 1


def test_worktree_stash_shared(tmp_path):
    repo = make_repo(tmp_path / "main-repo", upstream=True)
    (repo / "README.md").write_text("wip\n")
    git(repo, "stash", "-q")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(wt))
    assert inspect_repo(wt).stash_count == 1


def test_bare_repo_detached_head(tmp_path):
    make_repo(tmp_path / "src", upstream=True)
    bare = tmp_path / "src-remote.git"
    sha = subprocess.run(["git", "-C", str(bare), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    (bare / "HEAD").write_text(sha + "\n")
    s = inspect_repo(bare)
    assert s.bare and s.detached and s.last_commit_unix is not None


# --- CLI / OS edges ----------------------------------------------------------

class _TTY:
    def isatty(self):
        return True


class _Pipe:
    def isatty(self):
        return False


def test_color_enabled_rules():
    assert color_enabled(stream=_TTY(), environ={}, platform="linux")
    assert not color_enabled(stream=_Pipe(), environ={}, platform="linux")
    assert not color_enabled(stream=_TTY(), environ={"NO_COLOR": "1"},
                             platform="linux")
    assert not color_enabled(no_color=True, stream=_TTY(), environ={},
                             platform="linux")


def test_cli_nested_flag(tmp_path, capsys):
    outer = make_repo(tmp_path / "outer", upstream=True)
    make_repo(outer / "inner")
    assert main([str(tmp_path), "--json"]) == 0
    assert '"total": 2' in capsys.readouterr().out
    assert main([str(tmp_path), "--json", "--nested"]) == 0
    assert '"total": 3' in capsys.readouterr().out
