# Architecture

Three planes:

1. **Host intelligence** — Claude Code / Codex / Gemini / OpenCode / JCode / Krater / … perform reasoning and edits using *their* auth and model (`inherited`).
2. **Control plane** — deterministic `LoopEngine` phases, SQLite checkpoints, budgets, HITL, prompt compilation, worktrees.
3. **Verification plane** — git evidence, stack-aware tests/lint/types, security scanners, anti-cheat, design audit. Missing tools → `available: false`, never fake green.

See `src/uloop/control/engine.py` and `docs/compatibility-matrix.md`.
