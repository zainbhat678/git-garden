# git-garden 🌱

**Tend every local Git repo at once.**

![git-garden demo](https://raw.githubusercontent.com/zainbhat678/git-garden/main/assets/demo.gif)

You have 40 repos on disk. Three have unpushed commits. One is on a detached
HEAD. Two have stashes you forgot about. `git-garden` finds them all in one
command — no network, no account, nothing leaves your machine.

```console
$ git-garden ~/code
!   api-server   main        3d ago   1 modified, 1 untracked, 1 unpushed
!   experiments  (detached)  1w ago   detached HEAD
!   old-blog     main        8mo ago  no upstream (never pushed?), 1 stash
ok  notes        main        5h ago   clean

4 repos, 3 need attention.
```

## Why

`git status` answers for one repo. The question you actually have before
switching laptops, cleaning disk, or going on holiday is: **"is anything
uncommitted, unpushed, or forgotten anywhere on this machine?"**

git-garden answers that. It only reads — it never modifies, commits, pushes,
or deletes anything.

Per repo it reports: branch (or detached HEAD), modified / untracked /
conflicted file counts, commits ahead/behind upstream, upstream deleted on
the remote, branches that were never pushed, stash count, and how long ago
the last commit was. Bare repos and linked worktrees are recognised too.

## Install

Requires Python 3.10+ and `git` on your PATH. Zero dependencies.
One command to install, one to scan — no config, no account:

```bash
pipx install git+https://github.com/zainbhat678/git-garden
git-garden ~/code
```

No pipx, or the console script isn't on PATH? `python -m git_garden
~/code` works anywhere the package is installed. From a clone:
`pip install .`

PyPI release is prepared under the distribution name **`git-garden-cli`**
(the plain `git-garden` name belongs to an unrelated project); the command
is `git-garden` either way. See [docs/PUBLISHING.md](docs/PUBLISHING.md).

## Usage

```bash
git-garden ~/code ~/work        # scan folders (searches 4 levels deep)
git-garden --attention ~/code   # only repos that need you
git-garden --depth 2 ~/code     # shallower search (0 = the folders themselves)
git-garden --sort recent ~/code # attention (default) | name | recent
git-garden --paths ~/code       # full paths instead of names
git-garden --local-ok ~/code    # don't flag never-pushed local-only repos
git-garden --nested ~/code      # also find repos inside other repos
git-garden --ignore-ahead-behind ~/code  # counts shown, not flagged
git-garden --explain ~/code     # why each repo needs attention + next step
git-garden --json ~/code        # machine-readable output
git-garden --format markdown --explain ~/code   # report for CI summaries
git-garden --check ~/code       # exit 1 if anything needs attention (scripts/CI)
```

Example — a pre-holiday check in a shell profile or cron job:

```bash
git-garden --check --attention ~/code || echo "⚠ unpushed work somewhere"
```

JSON output is `{"schema_version": 1, "repos": [...], "summary": {...}}`
— documented in [docs/JSON.md](docs/JSON.md) with a formal
[JSON Schema](docs/git-garden.schema.json). Automation recipes
(CI summaries, gates, jq): [docs/AUTOMATION.md](docs/AUTOMATION.md).

## Safety

- **Truly read-only:** runs `git status` and `git log -1` with
  `--no-optional-locks`, so git doesn't even refresh the index. Stashes are
  counted from the reflog file. Nothing is written, ever.
- **No network calls.** Ahead/behind uses your existing upstream tracking
  info, so run `git fetch` yourself if you want it fresher.
- Skips `node_modules`, virtualenvs, and build output. Repo interiors are
  not searched (submodules excluded) unless `--nested`. Symlinked folders
  are not descended into, but a symlink straight to a repo counts.
  Unreadable folders produce a warning on stderr, never a silent skip.
- Fast enough for big trees: repos are inspected in parallel
  (`--jobs N`, default 8). Verify it yourself:
  `python benchmarks/bench_scan.py` (60 working repos + 60 bare
  remotes, correctness asserted, median of 3 runs).

## Roadmap

- [ ] `--fetch` opt-in refresh of upstream info
- [ ] Stale-branch report (merged branches safe to delete)
- [ ] Interactive mode: open the needy repo in your editor
- [ ] Homebrew / Scoop packages

## Contributing

Issues and PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
pip install -e ".[dev]"
python -m pytest                 # parser, real repos, remotes, unusual states
python -m coverage run -m pytest && python -m coverage report
python -m build && python scripts/verify_dist.py   # wheel+sdist install test
```

CI runs the suite on Ubuntu/macOS/Windows × Python 3.10–3.13, plus a
packaging job that builds the wheel and sdist, `twine check`s them,
and installs each into a clean venv on every OS to run the real
entry point.

## License

MIT
