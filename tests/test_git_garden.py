import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden.cli import main, render_table, sort_statuses
from git_garden.core import (
    RepoStatus, find_repos, human_age, inspect_repo,
    parse_status_porcelain, scan,
)


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


def make_repo(path: Path, *, upstream: bool = False) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("hi\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "init")
    if upstream:
        bare = path.parent / (path.name + "-remote.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        git(path, "remote", "add", "origin", str(bare))
        git(path, "push", "-q", "-u", "origin", "main")
    return path


# --- porcelain parsing -----------------------------------------------------

def test_parse_clean_with_upstream():
    s = parse_status_porcelain("## main...origin/main\n", RepoStatus("p", "p"))
    assert s.branch == "main" and s.has_upstream and not s.needs_attention


def test_parse_ahead_behind_dirty_untracked():
    text = "## dev...origin/dev [ahead 2, behind 1]\n M a.py\nA  b.py\n?? c.txt\n"
    s = parse_status_porcelain(text, RepoStatus("p", "p"))
    assert (s.ahead, s.behind, s.dirty_files, s.untracked_files) == (2, 1, 2, 1)
    assert s.needs_attention and "2 unpushed" in s.reasons


def test_parse_detached():
    s = parse_status_porcelain("## HEAD (no branch)\n", RepoStatus("p", "p"))
    assert s.detached and s.branch is None and s.needs_attention


def test_parse_dotted_branch_names():
    s = parse_status_porcelain(
        "## release/1.2.3...origin/release/1.2.3\n", RepoStatus("p", "p"))
    assert s.branch == "release/1.2.3" and s.has_upstream
    s = parse_status_porcelain("## feat.x\n", RepoStatus("p", "p"))
    assert s.branch == "feat.x" and not s.has_upstream


def test_parse_upstream_gone():
    s = parse_status_porcelain(
        "## main...origin/main [gone]\n", RepoStatus("p", "p"))
    assert s.upstream_gone and s.needs_attention
    assert "upstream gone" in s.reasons


def test_parse_no_commits_yet():
    s = parse_status_porcelain("## No commits yet on main\n?? a.txt\n",
                               RepoStatus("p", "p"))
    assert s.branch == "main" and s.untracked_files == 1


def test_parse_conflicts_counted_separately():
    s = parse_status_porcelain("## main...origin/main\nUU a.py\nAA b.py\n M c.py\n",
                               RepoStatus("p", "p"))
    assert s.conflicted_files == 2 and s.dirty_files == 1
    assert "2 conflicted" in s.reasons


def test_no_upstream_flagged_unless_local_ok():
    s = RepoStatus("p", "p", branch="main", last_commit_unix=123)
    assert s.needs_attention and any("no upstream" in r for r in s.reasons)
    s.flag_no_upstream = False
    assert not s.needs_attention
    # empty repo (no commits) is not flagged for missing upstream
    assert not RepoStatus("p", "p", branch="main").needs_attention


def test_human_age():
    now = 1_700_000_000
    assert human_age(now - 30, now) == "just now"
    assert human_age(now - 3 * 86400, now) == "3d ago"
    assert human_age(now - 400 * 86400, now) == "1y ago"
    assert human_age(None, now) == "no commits"
    assert human_age(now + 9999, now) == "just now"  # clock skew


# --- finding / inspecting real repos ---------------------------------------

def test_find_and_scan_real_repos(tmp_path):
    clean = make_repo(tmp_path / "clean", upstream=True)
    dirty = make_repo(tmp_path / "group" / "dirty")
    (dirty / "README.md").write_text("changed\n")
    (dirty / "new.txt").write_text("new\n")
    (tmp_path / "not-a-repo").mkdir()

    found = find_repos([tmp_path])
    assert {p.name for p in found} == {"clean", "clean-remote.git", "dirty"}

    by_name = {s.name: s for s in scan([tmp_path])}
    assert not by_name["clean"].needs_attention
    assert by_name["clean"].last_commit_subject == "init"
    assert by_name["dirty"].dirty_files == 1
    assert by_name["dirty"].untracked_files == 1
    assert "clean" in render_table(list(by_name.values()))


def test_local_only_repo_flagged_and_local_ok_suppresses(tmp_path):
    make_repo(tmp_path / "local")
    (s,) = scan([tmp_path])
    assert s.needs_attention and s.no_upstream
    (s,) = scan([tmp_path], flag_no_upstream=False)
    assert not s.needs_attention


def test_unpushed_commits_detected(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "second")
    (s,) = [x for x in scan([tmp_path]) if x.name == "r"]
    assert s.ahead == 1 and "1 unpushed" in s.reasons


def test_stash_detected(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "README.md").write_text("wip\n")
    git(repo, "stash", "-q")
    (s,) = [x for x in scan([tmp_path]) if x.name == "r"]
    assert s.stash_count == 1 and "1 stash" in s.reasons


def test_detached_head_detected(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    git(repo, "checkout", "-q", "--detach", "HEAD")
    (s,) = [x for x in scan([tmp_path]) if x.name == "r"]
    assert s.detached and s.needs_attention


def test_empty_repo_no_commits(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    s = inspect_repo(repo)
    assert s.branch == "main" and s.last_commit_unix is None and not s.error


def test_bare_repo_detected(tmp_path):
    make_repo(tmp_path / "src", upstream=True)  # creates src-remote.git
    s = inspect_repo(tmp_path / "src-remote.git")
    assert s.bare and s.branch == "main" and not s.needs_attention
    assert tmp_path / "src-remote.git" in find_repos([tmp_path])


def test_worktree_git_file_detected(tmp_path):
    repo = make_repo(tmp_path / "main-repo", upstream=True)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(wt))
    assert wt in find_repos([tmp_path])
    assert inspect_repo(wt).branch  # some branch, no error


def test_depth_limit_and_root_itself(tmp_path):
    make_repo(tmp_path / "a" / "b" / "deep")
    assert find_repos([tmp_path], max_depth=1) == []
    assert len(find_repos([tmp_path], max_depth=3)) == 1
    repo = make_repo(tmp_path / "top")
    assert find_repos([repo], max_depth=0) == [repo]


def test_overlapping_roots_deduped(tmp_path):
    make_repo(tmp_path / "r")
    assert len(find_repos([tmp_path, tmp_path / "r", tmp_path])) == 1


def test_skip_dirs_not_descended(tmp_path):
    make_repo(tmp_path / "node_modules" / "pkg")
    make_repo(tmp_path / "real")
    assert [p.name for p in find_repos([tmp_path])] == ["real"]


def test_corrupt_repo_reports_error_not_crash(tmp_path):
    bad = tmp_path / "bad"
    (bad / ".git").mkdir(parents=True)
    s = inspect_repo(bad)
    assert s.error and s.needs_attention


# --- CLI --------------------------------------------------------------------

def test_cli_json_and_check_exit_code(tmp_path, capsys):
    repo = make_repo(tmp_path / "r", upstream=True)
    assert main([str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"] == {"total": 2, "need_attention": 0}
    names = {r["name"]: r for r in data["repos"]}
    assert names["r"]["needs_attention"] is False
    assert "flag_no_upstream" not in names["r"]

    (repo / "x.txt").write_text("x\n")
    assert main([str(tmp_path), "--check"]) == 1
    capsys.readouterr()
    assert main([str(tmp_path), "--attention", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["repos"]) == 1 and data["repos"][0]["untracked_files"] == 1


def test_cli_empty_and_missing_folder(tmp_path, capsys):
    assert main([str(tmp_path)]) == 0
    assert "No Git repositories" in capsys.readouterr().out
    assert main([str(tmp_path / "nope")]) == 2
    assert "not a folder" in capsys.readouterr().err


def test_cli_attention_all_clean_message(tmp_path, capsys):
    make_repo(tmp_path / "r", upstream=True)
    assert main([str(tmp_path), "--attention"]) == 0
    assert "clean" in capsys.readouterr().out


def test_render_duplicate_names_disambiguated():
    a = RepoStatus("/code/work/api", "api", branch="main", has_upstream=True,
                   last_commit_unix=1)
    b = RepoStatus("/code/personal/api", "api", branch="main",
                   has_upstream=True, last_commit_unix=1)
    out = render_table([a, b])
    assert "work/api" in out and "personal/api" in out
    assert "/code/work/api" in render_table([a, b], full_paths=True)


def test_render_grammar_and_color():
    s = RepoStatus("p", "p", branch="main", dirty_files=1, last_commit_unix=1)
    out = render_table([s])
    assert "1 repo, 1 needs attention." in out
    assert "\033[" in render_table([s], color=True)
    assert "\033[" not in out


def test_sort_modes():
    clean = RepoStatus("a", "aaa", branch="main", has_upstream=True,
                       last_commit_unix=100)
    dirty = RepoStatus("z", "zzz", branch="main", dirty_files=1,
                       last_commit_unix=50)
    assert sort_statuses([clean, dirty], "attention")[0] is dirty
    assert sort_statuses([dirty, clean], "name")[0] is clean
    assert sort_statuses([dirty, clean], "recent")[0] is clean
