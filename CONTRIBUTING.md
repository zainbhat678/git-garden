# Contributing

Thanks for helping tend the garden. 🌱

```bash
git clone https://github.com/zainbhat678/git-garden
cd git-garden
pip install pytest
python -m pytest -q
PYTHONPATH=src python -m git_garden.cli ~/code   # try it without installing
```

Ground rules:

- **Read-only and offline, always.** No git command that writes, no network.
- **Zero runtime dependencies.** Stdlib only.
- Every behaviour change needs a test. Parser changes need a porcelain
  sample in `tests/test_git_garden.py`.
- Keep output stable and script-friendly: `--json` fields are an API.

Bug reports: include your OS, Python and git versions, and the
`git status --porcelain=v1 -b` output of the misreported repo if you can.
