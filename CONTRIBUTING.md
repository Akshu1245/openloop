# Contributing

Thanks for helping improve Universal Loop. Issues, small fixes and focused pull
requests are all welcome — you do not need to ask first for a bug fix.

## Principles

These are enforced by review, and partly by the discipline gates in the loop
itself:

1. **Host-native by default** — never require a second model API key for the
   happy path.
2. **Honest capabilities** — probe, don't assume; fall back to prompt-file mode
   and say so.
3. **Deterministic control and verify planes** — models never self-certify
   completion.
4. **Safety first** — HITL gates, budgets, anti-cheat, untrusted Markdown
   treated as data.
5. **Surgical changes** — smallest diff that makes the behaviour correct; no
   speculative abstractions.

## Dev setup

Linux / macOS:

```bash
git clone https://github.com/Akshu1245/openloop.git
cd openloop
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Checks

```bash
make check        # ruff + pytest, exactly what CI gates on
ruff check .
pytest -q
loop doctor       # readiness scoring on your own machine
```

Tests drive real `git` repositories. In sandboxes that forbid `git add`, those
tests skip with an explicit reason instead of failing — a clean local run there
is not full coverage. See [docs/status.md](docs/status.md).

## Pull request checklist

- [ ] Tests added or updated, and they fail before the fix
- [ ] `make check` is clean
- [ ] No silent provider fallback introduced
- [ ] New host capabilities are probed, or documented as scaffold
- [ ] Docs updated if CLI, config or UX changed
- [ ] `CHANGELOG.md` has an entry under the unreleased heading

## Reporting security issues

Do not open a public issue. Follow [SECURITY.md](SECURITY.md).
