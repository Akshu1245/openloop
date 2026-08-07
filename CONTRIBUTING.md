# Contributing

Thanks for helping improve Universal Loop.

## Principles

1. **Host-native by default** — never require API keys for the happy path.
2. **Honest capabilities** — probe, don’t assume; fall back to prompt-file.
3. **Deterministic control/verify planes** — models don’t self-certify completion.
4. **Safety first** — HITL gates, budgets, anti-cheat, untrusted Markdown as data.

## Dev setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -q
```

## PR checklist

- [ ] Tests added/updated
- [ ] No silent provider fallback introduced
- [ ] New host capabilities are probed or documented as scaffold
- [ ] Docs updated if CLI/UX changes
