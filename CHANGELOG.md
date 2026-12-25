# Changelog

## 0.1.0 — unreleased

- Scan folders for Git repos (working trees, bare repos, linked worktrees)
  and report dirty / untracked / conflicted files, ahead/behind upstream,
  deleted upstreams, never-pushed branches, stashes, detached HEADs.
- `--attention`, `--sort`, `--paths`, `--local-ok`, `--jobs`, `--no-color`,
  `--json`, `--check` (exit 1 for scripts/CI).
- Read-only (`--no-optional-locks`), no network, zero dependencies.
