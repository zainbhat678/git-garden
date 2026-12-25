# Automation: JSON, CI gates and reports

git-garden is built to be scripted. Three output formats, stable
exit codes, warnings on stderr only.

| Format | Flag | Use |
|---|---|---|
| Text | (default) | Humans in a terminal |
| JSON | `--json` / `--format json` | Scripts, editors, status bars — see [JSON.md](JSON.md) + [schema](git-garden.schema.json) |
| Markdown | `--format markdown` | CI job summaries, PR comments, report files |

Add `--explain` to text/markdown for *why* each repo needs attention
and the suggested next step. Add `--check` to exit `1` when anything
needs attention (otherwise `0`; `2` = no valid root folder).

## GitHub Actions job summary + gate

```yaml
- name: Repo health
  run: |
    pipx install git+https://github.com/zainbhat678/git-garden
    git-garden ~/code --format markdown --explain >> "$GITHUB_STEP_SUMMARY"
    git-garden ~/code --check --attention
```

The summary shows the report even when the gate then fails the job.

## Pre-holiday / cron check

```bash
git-garden --check --attention ~/code || echo "⚠ unpushed work somewhere"
```

## JSON in a script

```bash
git-garden ~/code --json | jq '.repos[] | select(.ahead > 0) | .path'
```

`summary` always counts the whole scan, even with `--attention`
(which filters `repos`). Branch on the numeric/boolean fields;
`reasons` wording is for humans, not a stable API.
