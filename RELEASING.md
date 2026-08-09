# Releasing

Canonical remote: **https://github.com/Akshu1245/openloop**
Package name `universal-loop`, command `loop`.

## 1. Pre-flight

```bash
make check                                  # ruff + pytest
python -m build && twine check dist/*       # packaging
python -m venv /tmp/wheelenv && /tmp/wheelenv/bin/pip install dist/*.whl
/tmp/wheelenv/bin/python .github/scripts/check_wheel_readiness.py
/tmp/wheelenv/bin/loop --help
```

Confirm `docs/status.md` still describes reality, and that
`CHANGELOG.md` has a dated section for the version in `pyproject.toml`.

## 2. Tag and push

```bash
git push origin main
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z
```

## 3. GitHub release

Create the release from the tag and paste the matching `CHANGELOG.md` section.
Wait for the `ci` and `wheel` jobs to go green on the tag before announcing.

## 4. Optional: PyPI

```bash
pip install build twine
python -m build
twine check dist/*
twine upload dist/*
```

## Version policy

`0.x` — minor bumps may change CLI surface; patch bumps are fixes and additive
flags only. Any change to verification, discipline gate semantics or autonomy
gating is called out explicitly in the changelog.
