# Changelog

All notable changes to this project are documented in this file.

## 0.1.1 — 2026-08-07

### Fixed (Windows readiness + data-loss guards)

- **`StateStore` corruption** — reconstructed `memory/store.py` after a broken merge left an `IndentationError` that prevented the package from importing.
- **Pytest discovery** — verification now finds `pytest`/`ruff` next to `sys.executable` (venv Scripts) and falls back to `python -m pytest` when the console script is not on `PATH`.
- **Process lifecycle (Windows)** — `process_alive()` handles WinError 87/6; timeout/cancel uses `taskkill /T /F` for process trees; orphaned host children are killed on timeout.
- **Merge / worktree tests** — `.loop/` gitignore is ensured so open SQLite WAL files cannot block branch switches; `loop init` appends `.loop/` and `.loop-write-lock` to project `.gitignore`.
- **Worktree clean** — never deletes dirty trees or active runs without explicit force (active runs still protected).
- **Verifier output redaction** — secrets in test/lint output are redacted before evidence is written.
- **Kill-mid-graph resume** — `RUNNING` jobs with no live process are reconciled and re-dispatchable.
- **Hard graph cancel** — `loop jobs cancel-graph` cancels pending **and** running jobs and terminates tracked host processes.

### Hardened

- SQLite WAL + busy timeout on run state and jobs DB
- Safe run export/import (zip bomb / path traversal / secret redaction)
- Skill projection into isolated host homes
- Repair-loop iteration counter across process restarts

## 0.1.0 — 2026-08-04

- Initial open-source release
- Host-native control plane with prompt-file fallback
- Adapters: Claude Code, Codex, Gemini/Antigravity, OpenCode, JCode, Krater, Goose, Aider, OpenHands, ACP/MCP scaffolds
- Deterministic phase engine, worktrees, budgets, HITL, readiness score
- Design intelligence (VoltAgent catalogue as untrusted refs)
- Semgrep / Gitleaks / Trivy integration when available
- Multi-agent job graph, parallel dispatch, merge-back
- Research / SEO / AEO / security orchestration surfaces
- Typer CLI, tests, Docker, install scripts
