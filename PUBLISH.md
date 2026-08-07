# Publish to GitHub

This tree is prepared as **universal-loop 0.1.1**. After cloning or copying this folder:

## 1. Replace owner placeholders

Search-replace `REPLACE_WITH_OWNER` in:

- `README.md`
- `pyproject.toml` (`[project.urls]`)

with your GitHub username or organization.

## 2. Create the remote and push

```powershell
# From this directory (if git is not initialized yet):
git init
git add -A
git commit -m "Release v0.1.1: host-native loop control plane (Windows-hardened)"
git branch -M main
gh repo create universal-loop --public --source=. --remote=origin --push
# Or:
# git remote add origin https://github.com/YOUR_USER/universal-loop.git
# git push -u origin main
```

## 3. Tag the release

```powershell
git tag -a v0.1.1 -m "v0.1.1"
git push origin v0.1.1
gh release create v0.1.1 --title "v0.1.1" --notes-file CHANGELOG.md
```

## 4. Confirm CI

GitHub Actions runs `ruff` + `pytest` on Ubuntu and Windows for Python 3.11 and 3.12. Wait for the green check on `main`.

## 5. Optional: PyPI

```powershell
pip install build twine
python -m build
twine check dist/*
# twine upload dist/*
```

## Verified before package

- `pytest -q` — **368 passed** (Windows)
- `ruff check src tests` — clean
- Package installs editable as `loop` CLI
