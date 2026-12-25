# Changelog

## 0.2.0 — unreleased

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

## 0.1.0 — unreleased

- Scan folders for Git repos (working trees, bare repos, linked worktrees)
  and report dirty / untracked / conflicted files, ahead/behind upstream,
  deleted upstreams, never-pushed branches, stashes, detached HEADs.
- `--attention`, `--sort`, `--paths`, `--local-ok`, `--jobs`, `--no-color`,
  `--json`, `--check` (exit 1 for scripts/CI).
- Read-only (`--no-optional-locks`), no network, zero dependencies.
