# Changelog

## 0.2.0 — unreleased

- Helium review fixes: repo config can no longer execute commands
  during inspection (fsmonitor/alternate-refs/signature checks off,
  pager off, untracked cache off); Windows Unicode output (UTF-8
  stdio, wide-char table alignment); branches named `HEAD`/`HEAD-*`
  no longer read as detached; phantom stash reflogs without a stash
  ref no longer flag; corrupt bare repos surface as errors; bisect
  advice uses valid commands; `.git` file reads are bounded/streamed;
  `--ignore-ahead-behind` reports counts without flagging them;
  `--explain`/`--paths`/warnings now apply to JSON output
  (`explanations`, `display_name`, top-level `warnings`).

- `--nested`: also find repos inside other repos.
- Hardening from external review: inherited `GIT_*` env vars can no longer
  hijack inspection; untracked files are shown even if user config hides
  them; fake bare-repo layouts rejected; unreadable folders warn instead of
  being silently skipped; symlinks straight to a repo are found; stash
  count falls back to `git stash list` when the reflog is gone; one broken
  repo never sinks a parallel scan; `--jobs` capped at 64; non-UTF-8
  paths/subjects cannot crash inspection; Windows ANSI colour via VT mode.
- Distribution renamed to `git-garden-cli` for PyPI (name collision);
  command stays `git-garden`. Trusted-publishing workflow added.
- Terminal demo GIF generated from a real scan (`assets/make_demo.py`).
- Interrupted operations detected (`merge`/`rebase`/`cherry-pick`/
  `revert`/`bisect` in progress) instead of a bare "detached HEAD".
- Duplicate repo names disambiguate past one parent (`a/work/api` vs
  `b/work/api`), case-insensitively, Windows/UNC paths included.
- `--explain`: why each repo needs attention + suggested next step.
- `--format markdown` reports for CI summaries; `--format json` alias;
  JSON gains `schema_version: 1`, documented in `docs/JSON.md` with a
  formal JSON Schema; automation recipes in `docs/AUTOMATION.md`.
- `python -m git_garden` entry point (zero-friction when the console
  script is not on PATH).
- CI packaging job: build wheel+sdist, `twine check`, install each
  into a clean venv on Ubuntu/macOS/Windows and run it
  (`scripts/verify_dist.py`). Large-scale benchmark with correctness
  assertions: `benchmarks/bench_scan.py`.

## 0.1.0 — unreleased

- Scan folders for Git repos (working trees, bare repos, linked worktrees)
  and report dirty / untracked / conflicted files, ahead/behind upstream,
  deleted upstreams, never-pushed branches, stashes, detached HEADs.
- `--attention`, `--sort`, `--paths`, `--local-ok`, `--jobs`, `--no-color`,
  `--json`, `--check` (exit 1 for scripts/CI).
- Read-only (`--no-optional-locks`), no network, zero dependencies.
