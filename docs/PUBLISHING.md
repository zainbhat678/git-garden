# Publishing to PyPI

Status: **prepared, not published.** No credentials are stored in this repo.

## Name

The PyPI name `git-garden` already belongs to an unrelated project, so the
distribution is **`git-garden-cli`** (checked 25 Dec 2026: no such project).
The installed command is still `git-garden`.

## One-time setup (maintainer, in a browser)

1. Create a PyPI account with 2FA.
2. PyPI → Your projects → Publishing → add a *pending* trusted publisher:
   - PyPI project name: `git-garden-cli`
   - Owner: `zainbhat678`, Repository: `git-garden`
   - Workflow: `publish.yml`, Environment: `pypi`
3. GitHub repo → Settings → Environments → create `pypi`
   (optionally require reviewer approval before publish).

## Release

1. Bump `__version__` in `src/git_garden/__init__.py`, update CHANGELOG.
2. Verify locally:
   ```bash
   pip install -e ".[dev]"
   python -m pytest
   python -m build && python -m twine check dist/*
   ```
3. Create a GitHub release `vX.Y.Z`. The `publish.yml` workflow builds and
   uploads via trusted publishing (OIDC) — no API token needed.
4. Verify: `pipx install git-garden-cli && git-garden --version`
