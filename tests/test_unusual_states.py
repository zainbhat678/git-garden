"""Unusual Git states: interrupted operations, renames, ignores,
orphans, shallow clones, broken .git files, locks, submodules."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden.core import find_repos, inspect_repo, parse_status_porcelain, RepoStatus
from test_git_garden import git, make_repo


def _conflicting_branches(repo: Path) -> None:
    git(repo, "checkout", "-qb", "feat")
    (repo / "README.md").write_text("feat\n")
    git(repo, "commit", "-qam", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "README.md").write_text("main\n")
    git(repo, "commit", "-qam", "main2")


def test_merge_in_progress_with_conflict(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    _conflicting_branches(repo)
    assert subprocess.run(["git", "-C", str(repo), "merge", "feat"],
                          capture_output=True).returncode != 0
    s = inspect_repo(repo)
    assert s.operation == "merge" and s.conflicted_files == 1
    assert s.needs_attention and "merge in progress" in s.reasons
    assert "1 conflicted" in s.reasons


def test_rebase_in_progress_not_just_detached(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    _conflicting_branches(repo)
    git(repo, "checkout", "-q", "feat")
    assert subprocess.run(["git", "-C", str(repo), "rebase", "main"],
                          capture_output=True).returncode != 0
    s = inspect_repo(repo)
    # Porcelain says "HEAD (no branch)"; the operation is the real story.
    assert s.detached and s.operation == "rebase"
    assert s.conflicted_files == 1 and "rebase in progress" in s.reasons


def test_cherry_pick_in_progress(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    _conflicting_branches(repo)
    assert subprocess.run(
        ["git", "-C", str(repo), "cherry-pick", "feat"],
        capture_output=True).returncode != 0
    s = inspect_repo(repo)
    assert s.operation == "cherry-pick" and s.conflicted_files == 1


def test_operation_clean_state_is_none(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    assert inspect_repo(repo).operation is None


def test_rename_staged_delete_ignored_untracked_dir(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "g.txt").write_text("g\n")
    (repo / ".gitignore").write_text("*.log\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "add")
    git(repo, "mv", "README.md", "renamed.md")   # staged rename: 1 dirty
    git(repo, "rm", "-q", "g.txt")               # staged delete: 1 dirty
    (repo / "x.log").write_text("ignored\n")     # ignored: never counted
    (repo / "newdir").mkdir()
    (repo / "newdir" / "a.txt").write_text("a\n")
    (repo / "newdir" / "b.txt").write_text("b\n")  # untracked dir counts once
    s = inspect_repo(repo)
    assert (s.dirty_files, s.untracked_files, s.conflicted_files) == (2, 1, 0)


def test_typechange_counts_dirty(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "README.md").unlink()
    (repo / "README.md").symlink_to("nowhere")
    s = inspect_repo(repo)
    assert s.dirty_files == 1 and s.needs_attention


def test_orphan_branch_no_commits(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    git(repo, "checkout", "-q", "--orphan", "fresh")
    git(repo, "rm", "-q", "-rf", ".")
    s = inspect_repo(repo)
    assert s.branch == "fresh" and s.last_commit_unix is None
    assert not s.error and not s.no_upstream  # nothing to push yet


def test_empty_repo_with_staged_file(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", ".")
    s = inspect_repo(repo)
    assert s.branch == "main" and s.dirty_files == 1
    assert s.last_commit_unix is None and s.needs_attention


def test_shallow_clone(tmp_path):
    src = make_repo(tmp_path / "src")
    (src / "h.txt").write_text("h\n")
    git(src, "add", ".")
    git(src, "commit", "-qm", "second")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1",
                    f"file://{src}", str(shallow)], check=True)
    s = inspect_repo(shallow)
    assert not s.error and s.branch == "main" and s.has_upstream
    assert s.last_commit_subject == "second"


def test_broken_git_file_reports_error(tmp_path):
    repo = tmp_path / "broken"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: /nonexistent/xyz\n")
    assert repo in find_repos([tmp_path])  # discovered...
    s = inspect_repo(repo)                  # ...but reported, not crashed
    assert s.error and s.needs_attention


def test_index_lock_does_not_block_readonly_scan(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / ".git" / "index.lock").write_text("")  # crashed git process
    s = inspect_repo(repo)
    assert not s.error and s.branch == "main"


def test_upstream_gone_real_remote(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    git(repo, "checkout", "-qb", "feat")
    git(repo, "push", "-q", "-u", "origin", "feat")
    git(repo, "push", "-q", "origin", "--delete", "feat")
    git(repo, "fetch", "-q", "--prune")
    s = inspect_repo(repo)
    assert s.upstream_gone and s.needs_attention
    assert "upstream gone" in s.reasons


def test_multiple_stashes_counted(tmp_path):
    repo = make_repo(tmp_path / "r", upstream=True)
    for i in range(3):
        (repo / "README.md").write_text(f"wip {i}\n")
        git(repo, "stash", "-q")
    s = inspect_repo(repo)
    assert s.stash_count == 3 and "3 stashes" in s.reasons


def test_dirty_submodule_counts_in_parent(tmp_path):
    sub = make_repo(tmp_path / "sub")
    repo = make_repo(tmp_path / "r", upstream=True)
    git(repo, "config", "protocol.file.allow", "always")
    git(repo, "-c", "protocol.file.allow=always",
        "submodule", "add", "-q", str(sub), "vendor-sub")
    git(repo, "commit", "-qm", "add submodule")
    git(repo, "push", "-q")
    assert not inspect_repo(repo).needs_attention
    (repo / "vendor-sub" / "README.md").write_text("dirty\n")
    s = inspect_repo(repo)
    assert s.dirty_files == 1 and s.needs_attention


def test_parse_all_conflict_codes_and_ignored():
    text = ("## main...origin/main\nDD a\nAU b\nUD c\nUA d\nDU e\nAA f\n"
            "UU g\n!! ignored.log\n")
    s = parse_status_porcelain(text, RepoStatus("p", "p"))
    assert s.conflicted_files == 7 and s.dirty_files == 0


def test_parse_branch_with_slashes_and_brackets_in_subject():
    # Branch names cannot contain spaces, so " [" only starts tracking info.
    s = parse_status_porcelain(
        "## fix/a-b_c.d...origin/fix/a-b_c.d [ahead 10]\n",
        RepoStatus("p", "p"))
    assert s.branch == "fix/a-b_c.d" and s.ahead == 10 and s.has_upstream
