"""Windows-specific behaviour + JSON schema + duplicate-name depth.

Windows path/colour logic is unit-tested on every OS (it must not
depend on the host), and filesystem cases that only exist on Windows
run there in CI.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from git_garden import cli
from git_garden.cli import _display_names, main, render_table
from git_garden.core import RepoStatus, inspect_repo, parse_status_porcelain
from test_git_garden import make_repo


def status(path, name=None, **kw):
    kw.setdefault("branch", "main")
    kw.setdefault("has_upstream", True)
    kw.setdefault("last_commit_unix", 1)
    return RepoStatus(path, name or Path(path.replace("\\", "/")).name, **kw)


# --- duplicate-name disambiguation beyond one parent ------------------------

def test_same_parent_and_name_disambiguated_by_grandparent():
    a = status("/home/a/work/api")
    b = status("/home/b/work/api")
    assert _display_names([a, b], False) == ["a/work/api", "b/work/api"]


def test_unique_names_stay_short():
    a, b = status("/x/work/api"), status("/y/work/web")
    assert _display_names([a, b], False) == ["api", "web"]


def test_case_only_difference_is_ambiguous():
    a, b = status("/x/Api", "Api"), status("/y/api", "api")
    names = _display_names([a, b], False)
    assert names == ["x/Api", "y/api"]


def test_absolute_vs_relative_same_suffix():
    a, b = status("/work/api"), status("work/api")
    assert _display_names([a, b], False) == ["/work/api", "work/api"]


def test_windows_paths_disambiguate_on_any_os():
    a = status(r"C:\Users\a\work\api", "api")
    b = status(r"C:\Users\b\work\api", "api")
    assert _display_names([a, b], False) == ["a/work/api", "b/work/api"]


def test_windows_drive_letter_distinguishes():
    a = status(r"C:\work\api", "api")
    b = status(r"D:\work\api", "api")
    assert _display_names([a, b], False) == ["C:/work/api", "D:/work/api"]


def test_unc_paths_disambiguate():
    a = status(r"\\server1\share\work\api", "api")
    b = status(r"\\server2\share\work\api", "api")
    names = _display_names([a, b], False)
    assert len(set(names)) == 2 and all(n.endswith("work/api") for n in names)


def test_render_table_uses_deep_disambiguation():
    out = render_table([status("/a/work/api"), status("/b/work/api")])
    assert "a/work/api" in out and "b/work/api" in out


# --- Windows colour / console ------------------------------------------------

class _TTY:
    def isatty(self):
        return True


def test_windows_color_requires_vt(monkeypatch):
    monkeypatch.setattr(cli, "_enable_windows_vt", lambda: True)
    assert cli.color_enabled(stream=_TTY(), environ={}, platform="win32")
    monkeypatch.setattr(cli, "_enable_windows_vt", lambda: False)
    assert not cli.color_enabled(stream=_TTY(), environ={}, platform="win32")


def test_windows_vt_failure_is_safe(monkeypatch):
    # No ctypes.windll on POSIX: must return False, never raise.
    if os.name != "nt":
        assert cli._enable_windows_vt() is False


def test_parse_crlf_porcelain():
    text = "## main...origin/main [ahead 1]\r\n M a.py\r\n?? b.txt\r\n"
    s = parse_status_porcelain(text, RepoStatus("p", "p"))
    assert (s.branch, s.ahead, s.dirty_files, s.untracked_files) == \
        ("main", 1, 1, 1)


def test_git_invoked_without_shell(monkeypatch, tmp_path):
    # Paths with spaces/metacharacters must reach git as one argv item.
    repo = make_repo(tmp_path / "repo with spaces & (parens)")
    seen = {}
    real_run = subprocess.run

    def spy(cmd, **kw):
        seen.setdefault("cmds", []).append(cmd)
        assert not kw.get("shell"), "git must never run through a shell"
        return real_run(cmd, **kw)

    monkeypatch.setattr("git_garden.core.subprocess.run", spy)
    s = inspect_repo(repo)
    assert not s.error
    assert all(str(repo) in cmd for cmd in seen["cmds"])


@pytest.mark.skipif(os.name != "nt", reason="Windows filesystem semantics")
def test_windows_case_insensitive_repo_discovery(tmp_path):
    from git_garden.core import find_repos
    make_repo(tmp_path / "MyRepo")
    assert [p.name for p in find_repos([tmp_path])] == ["MyRepo"]
    # Overlapping roots differing only by case de-dupe on Windows.
    assert len(find_repos([tmp_path, Path(str(tmp_path).upper())])) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows filesystem semantics")
def test_windows_long_and_unicode_paths(tmp_path):
    deep = tmp_path / ("d" * 60) / ("e" * 60) / "répo-☕"
    make_repo(deep)
    s = inspect_repo(deep)
    assert not s.error and s.branch == "main"


# --- JSON schema --------------------------------------------------------------

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "docs"
     / "git-garden.schema.json").read_text())


def _check_type(value, spec):
    types = spec.get("type")
    if types is None:
        return
    if isinstance(types, str):
        types = [types]
    ok = any(
        (t == "null" and value is None)
        or (t == "boolean" and isinstance(value, bool))
        or (t == "integer" and isinstance(value, int)
            and not isinstance(value, bool))
        or (t == "string" and isinstance(value, str))
        or (t == "array" and isinstance(value, list))
        or (t == "object" and isinstance(value, dict))
        for t in types)
    assert ok, f"{value!r} does not match {spec}"
    if "enum" in spec:
        assert value in spec["enum"]
    if "const" in spec:
        assert value == spec["const"]
    if isinstance(value, int) and "minimum" in spec:
        assert value >= spec["minimum"]


def assert_matches_schema(data):
    assert set(data) == set(SCHEMA["required"])
    _check_type(data["schema_version"],
                SCHEMA["properties"]["schema_version"])
    repo_spec = SCHEMA["$defs"]["repo"]
    for repo in data["repos"]:
        assert set(repo) == set(repo_spec["required"]), (
            set(repo) ^ set(repo_spec["required"]))
        for field, spec in repo_spec["properties"].items():
            _check_type(repo[field], spec)
    assert set(data["summary"]) == {"total", "need_attention"}


def test_json_output_matches_shipped_schema(tmp_path, capsys):
    repo = make_repo(tmp_path / "r", upstream=True)
    (repo / "x.txt").write_text("x\n")
    assert main([str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert_matches_schema(data)
    by_name = {r["name"]: r for r in data["repos"]}
    assert by_name["r"]["operation"] is None
    assert by_name["r"]["needs_attention"] is True


def test_json_error_repo_matches_schema(tmp_path, capsys):
    bad = tmp_path / "bad"
    (bad / ".git").mkdir(parents=True)
    assert main([str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert_matches_schema(data)
    assert data["repos"][0]["error"]
