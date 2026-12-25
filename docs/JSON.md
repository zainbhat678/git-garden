# `git-garden --json` output

Machine-readable output for scripts, editors, status bars and CI.
A formal [JSON Schema](git-garden.schema.json) (draft 2020-12) ships
next to this file; validate against it if you build on the output.

## Stability

- `schema_version` is `1`. Within a schema version, fields are only
  ever **added**; nothing is renamed, removed or re-typed. New fields
  may appear, so ignore unknown keys rather than failing on them
  (the shipped schema is strict for the fields of this release).
- A breaking change bumps `schema_version`.
- Warnings (unreadable folders) go to stderr **and** the top-level
  `warnings` array, so JSON consumers need not scrape stderr.
- `--explain` populates each repo's `explanations`; `--paths` makes
  `display_name` the full path (otherwise the disambiguated label).
- With `--attention`, `repos` contains only repos needing attention,
  but `summary` still counts everything scanned.
- Exit codes are unchanged by `--json`: `0` ok, `1` with `--check`
  when something needs attention, `2` when no valid root folder.

## Example

```json
{
  "schema_version": 1,
  "repos": [
    {
      "path": "/home/you/code/api-server",
      "name": "api-server",
      "branch": "main",
      "detached": false,
      "bare": false,
      "dirty_files": 1,
      "untracked_files": 1,
      "conflicted_files": 0,
      "ahead": 1,
      "behind": 0,
      "has_upstream": true,
      "upstream_gone": false,
      "stash_count": 0,
      "operation": null,
      "last_commit_unix": 1798191571,
      "last_commit_subject": "fix auth timeout",
      "error": null,
      "needs_attention": true,
      "reasons": ["1 modified", "1 untracked", "1 unpushed"],
      "display_name": "api-server",
      "explanations": []
    }
  ],
  "warnings": [],
  "summary": { "total": 1, "need_attention": 1 }
}
```

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | integer | Output schema version (currently `1`). |
| `repos` | array | One object per repo shown (see `--attention` above), in the `--sort` order. |
| `warnings` | array of string | Non-fatal scan warnings (e.g. unreadable folders). Also printed to stderr. |
| `summary.total` | integer | Repos found in the scan. |
| `summary.need_attention` | integer | Of those, how many have `needs_attention: true`. |

## Repo object

| Field | Type | Meaning |
|---|---|---|
| `path` | string | Path as discovered (root argument + relative part). Not guaranteed absolute or symlink-resolved; use it as an opaque locator. |
| `name` | string | Final path component. **Not unique** — two repos can share a name; key on `path`. |
| `branch` | string \| null | Current branch; `null` when detached or unreadable. For an empty repo, the unborn branch name. |
| `detached` | boolean | HEAD is detached (includes mid-rebase). |
| `bare` | boolean | Bare repository (no working tree). Bare repos report `has_upstream: true` and no file counts. |
| `dirty_files` | integer | Tracked files modified, staged, deleted, renamed or type-changed. A dirty submodule counts as one. |
| `untracked_files` | integer | Untracked entries; an untracked directory counts once, however many files it holds. Ignored files never count. |
| `conflicted_files` | integer | Unmerged paths (merge/rebase/cherry-pick conflicts). Counted separately from `dirty_files`. |
| `ahead` | integer | Commits ahead of the upstream tracking branch (unpushed). Based on local tracking refs — no fetch is performed. |
| `behind` | integer | Commits behind the upstream tracking branch, same caveat. |
| `has_upstream` | boolean | Current branch tracks an upstream. |
| `upstream_gone` | boolean | Upstream branch was deleted on the remote (tracking ref gone). |
| `stash_count` | integer | Entries in the stash (shared across linked worktrees). |
| `operation` | string \| null | Interrupted operation: `"merge"`, `"rebase"`, `"cherry-pick"`, `"revert"`, `"bisect"`, else `null`. |
| `last_commit_unix` | integer \| null | Committer time of HEAD (bare: newest across all refs), seconds since epoch; `null` for empty repos/errors. |
| `last_commit_subject` | string \| null | Subject line of that commit, truncated to 80 chars; `null` as above. May contain any Unicode; invalid bytes are replaced, never fatal. |
| `error` | string \| null | Why inspection failed (corrupt repo, git missing/timed out), first line only, max 120 chars. Other fields are then best-effort defaults. |
| `needs_attention` | boolean | True if any of: error, operation, detached, conflicted/dirty/untracked files, ahead/behind, upstream gone, never-pushed branch (unless `--local-ok`), or a stash. This is the `--check`/`--attention` predicate. |
| `display_name` | string | Label for display: disambiguated name, or full path with `--paths`. |
| `explanations` | array of object | `{why, next_step}` per attention reason; populated only with `--explain`, else `[]`. |
| `reasons` | array of string | Human-readable causes, e.g. `"2 unpushed"`, `"rebase in progress"`. Wording is **not** a stable API — branch on the numeric/boolean fields, display `reasons` to humans. Empty when clean. |
