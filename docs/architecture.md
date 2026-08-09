# Architecture

Four planes:

1. **Host intelligence** — Claude Code / Codex / Gemini / OpenCode / JCode / Krater / … perform reasoning and edits using *their* auth and model (`inherited`).
2. **Control plane** — deterministic `LoopEngine` phases, SQLite checkpoints, budgets, HITL, prompt compilation, worktrees.
3. **Verification plane** — git evidence, stack-aware tests/lint/types, security scanners, anti-cheat, design audit. Missing tools → `available: false`, never fake green.
4. **Evolution plane** — verified runs stage reusable context/skill candidates. Safety screening, comparative benchmarks, explicit promotion and drift-safe rollback decide what becomes active. Core policy never self-activates.

The planes deliberately separate authority: hosts create, verification proves, and evolution
may only promote behavior that beats a baseline. See `src/uloop/control/engine.py`,
`docs/evolution.md` and `docs/compatibility-matrix.md`.
