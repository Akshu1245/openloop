# Publish to GitHub

Canonical remote: **https://github.com/Akshu1245/openloop**

Package version: **0.1.1** (CLI package name remains `universal-loop` / command `loop`).

## Push (already done for first release)

```powershell
git branch -M main
git remote add origin https://github.com/Akshu1245/openloop.git
git push -u origin main
git tag -a v0.1.1 -m "v0.1.1"
git push origin v0.1.1
```

## Confirm CI

GitHub Actions runs `ruff` + `pytest` on Ubuntu and Windows for Python 3.11 and 3.12.

## Optional: PyPI

```powershell
pip install build twine
python -m build
twine check dist/*
# twine upload dist/*
```
