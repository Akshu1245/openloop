# Changelog

All notable changes to this project are documented in this file.

## 0.2.0 — 2026-08-08

### Added — governed evolution and runtime interoperability

- `loop evolve`: durable candidate queue with verified-run provenance, security quarantine,
  comparative benchmark gates, explicit promotion/rejection, and drift-safe rollback.
- Verified runs automatically *stage* reusable context/skill candidates. They never silently
  promote them, including at L3. Prompt/routing candidates cannot self-activate.
- Metadata-first on-demand skill selection with `description`, `tags`, `triggers`, version,
  author, license and `allowed_tools` support in `SKILL.md` front matter.
- Conservative Agent Zero, Hermes and OpenClaw host adapters. A missing/unknown headless
  contract falls back to a bounded prompt file rather than guessing an unsafe invocation.
- Explicit VoltAgent workflow bridge via `LOOP_VOLTAGENT_CMD`.
- All bundled specialist prompts now carry evidence-level, executable-handoff and governed
  learning rules in addition to their role-specific operating procedures.
- Runtime ecosystem and evolution architecture documentation plus regression tests.

### Changed

- Public branding is now **OpenLoop**. The Python distribution remains `universal-loop` in
  0.2 for installation/backward compatibility; the `loop` command is unchanged.
- Skill selection no longer injects the first N skills by directory order. Only relevant
  skills are projected into the host context.

## 0.1.9 — 2026-08-08

### Added — Knowledge Graph plane

- **`uloop.graph`** — a host-agnostic project knowledge graph. Reads
  [graphify](https://github.com/Graphify-Labs/graphify) `graph.json` directly
  when present, shells out to `graphify` when it is on `PATH`, and falls back to
  a dependency-free lexical extractor (~16 languages) so the plane can never
  hard-fail on a missing dependency.
- **Delivered to every host, not per-assistant skill files.** The graph is
  pre-answered against the bounded task and compiled into the prompt for all
  15+ hosts in the registry — including hosts with no skill mechanism at all.
- **Budgeted and sacrificial.** The briefing is capped at ~1,400 tokens and is
  first in `TRIM_ORDER`, so orientation is trimmed before anything
  correctness-bearing.
- **Provenance end to end.** `EXTRACTED` versus `INFERRED` survives into the
  host prompt, where inferred relations are marked `?` with an instruction to
  verify. `loop graph status` always discloses the generator and precision.
- **`loop graph`** — `build`, `status`, `query`, `explain`, `path`, `brief`,
  `skill`; all with `--json`.
- **One host-neutral skill** replaces the N-assistants-N-markdown-files model;
  a test asserts no assistant is named in the skill body.
- `docs/knowledge-graph.md`, and 15 tests in `tests/test_graph_plane.py`.

### Note

A missing, stale or malformed graph degrades the prompt and never fails a run.
The graph never verifies anything: tests and deterministic checks still decide.

## 0.1.8 — 2026-08-07

### Changed (open-source readiness)

No behaviour changes to the loop itself. This release makes the repository
honest and navigable for outside contributors.

- **Restricted-environment test guard** — `tests/conftest.py` now converts the
  one unrunnable condition (a `git` subprocess denied by a sandbox or locked
  down CI image) into an explicit skip with a reason. Any other `git` failure
  still fails loudly. A sandboxed run reports `360 passed, 90 skipped` instead
  of 90 misleading errors.
- **Repo root cleaned** — the eleven historical build reports moved to
  `docs/history/`, with an index stating plainly that they are frozen
  snapshots, not current status.
- **`docs/status.md`** — single source of truth for what is verified today, the
  commands to re-verify it, honest capability boundaries (cooperative stop,
  best-effort redaction, fail-open bridge), and what is deliberately not
  planned.
- **Contributor path** — Contributor Covenant 2.1 code of conduct, a
  `CONTRIBUTING.md` with POSIX and Windows setup plus a real PR checklist, and
  `PUBLISH.md` replaced by `RELEASING.md` with a pre-flight that matches CI
  (the old file still advertised 0.1.1).
- **One version number** — `uloop.__version__` now reads the installed
  distribution metadata instead of a hand-maintained literal that had drifted to
  `0.1.1` six releases behind. Added `loop --version` / `-V` alongside the
  existing `loop version`, and a test that fails if either drifts from
  `pyproject.toml`.
- **Lint parity** — `ruff check .` (was `src tests`) in CI and `make lint`, so
  `scripts/` is covered; two `EXE001` shebang findings fixed. Added
  `make check` and `make build`.

## 0.1.7 — 2026-08-07

### Added (native control-room bridge)

The dashboard could already display a run; nothing in the CLI reported one. Closed with a stdlib-only bridge wired into the engine's phase loop.

- **`uloop/control/bridge.py`** — `DashboardBridge` posts `run.start`, `phase.start`/`phase.end`, `budget`, `gate`, `approval.request`, `log`, `heartbeat` and `run.end` to `/api/public/loop/events`, and drains operator directives from `/api/public/loop/poll`.
- **Wired into `run_until_pause`** — commands are honoured at phase boundaries, then the phase is announced, run, and reported with its real outcome. A phase that yielded (waiting on a host or an approval) is logged as waiting, never as passed.
- **Real numbers, one source** — prompt tokens come from `prompt_budget.json`, so the dashboard shows what the budget enforcer measured. Verification checks and discipline gates are mirrored as `gate` events.
- **Fail-open** — every network path is wrapped, failures are counted, and the bridge disables itself after 3 consecutive failures. An unreachable, slow or hostile control room cannot change a run's outcome; the worst it can do is stop one.
- **Honest stop** — cooperative, delivered at the next phase boundary, recorded as `operator_stop` in `.loop/runs.jsonl` with terminal status `cancelled`. A latched global emergency stop is honoured with no per-run command queued.
- **Minimal payloads** — no diffs, prompts, file contents or environment leave the machine; goal text is truncated.
- **CLI** — `loop start --dashboard/--dashboard-token` (plus `ULOOP_DASHBOARD_URL`/`ULOOP_DASHBOARD_TOKEN`), `loop start --allow <glob>` to declare write scope for the surgical gate, and `loop dashboard ping` to verify reachability before betting a run on it.
- [docs/control-room-bridge.md](docs/control-room-bridge.md) and 13 tests driving a real HTTP server (auth header, truncation, junk bodies, HTTP 500, unknown commands, self-disable).

## 0.1.6 — 2026-08-07

### Added (prompt token budget)

The loop bounded iterations, repairs, files, lines, wall-clock and dollars — but never the prompt itself, which is what actually drives cost. Closed deterministically, with no model call.

- **`uloop/context/budget.py`** — `estimate_tokens` (offline, errs high) and `enforce_prompt_budget`, which shrinks then drops supplemental sections in a fixed, auditable order until the prompt fits.
- **Invariants are never trimmed** — goal summary, bounded task, exact success criteria, allowed/prohibited files, required evidence, stop condition and return protocol. A budget that could erase those would trade cost for correctness.
- **No silent truncation** — a visible marker is left in the prompt at every trim, and `write_next_prompt` emits `.loop/evidence/<run-id>/prompt_budget.json` with tokens before/after and one record per trim. Hard truncation is a last-resort backstop and is flagged as such.
- **Enforced centrally** in `compile_prompt`, which every host adapter funnels through, so a new host cannot bypass the budget.
- **Ledger auto-eviction** — `ContextLedger.put` prunes coldest-first on every write (never evicting the variable just written), so an unattended L3 run cannot grow `.loop/context/vars/` without bound.
- **Config + env** — `budget.max_prompt_tokens` (24 000) / `ULOOP_MAX_PROMPT_TOKENS`, `budget.context_ledger_mb` (64) / `ULOOP_CONTEXT_LEDGER_BYTES`, with a 1 200-token floor.
- **`loop context budget`** — prints the ceiling, what the handle index costs, ledger usage, and `inline_tokens_avoided`.
- [docs/prompt-budget.md](docs/prompt-budget.md) and 7 unit tests (estimator, env/floor resolution, invariant survival, visible markers, evidence file, eviction).

## 0.1.4 — 2026-08-07

### Added (discipline plane)

Andrej Karpathy's four LLM-coding principles, implemented as machine-checked controls instead of prose advice. No model call anywhere in this plane — the same diff and session note always produce the same report.

- **The charter** (`uloop/discipline/charter.py`) — four principles (think before coding, simplicity first, surgical changes, goal-driven execution), each with concrete checks and a named gate, injected into every bounded-execution prompt as a contract rather than a suggestion.
- **The declaration ledger** (`uloop/discipline/ledger.py`) — the host must end its session with parseable `ASSUMPTION:` / `AMBIGUITY:` / `TRADEOFF:` / `PUSHBACK:` / `OUT_OF_SCOPE:` lines. Silence on a non-trivial diff **fails** the gate: silence is an unmanaged assumption, not certainty. `ASSUMPTION: none` is an explicit, auditable claim. Every block is journalled to `.loop/discipline/DECLARATIONS.jsonl`.
- **Deterministic diff gates** (`uloop/discipline/gates.py`, `diffscan.py`) — size and new-abstraction budgets, speculative-code shapes (`for future use`, `just in case`), out-of-scope files against the task's `allowed_files`, orphaned comment deletions, and formatting-only churn. Scored 0–100 and written to `.loop/evidence/<run-id>/discipline.{json,md}`.
- **Autonomy-aware strictness** — advisory at L1/L2 (findings become run warnings); at L3, where nobody is watching, warnings become failures and a failed gate marks the verification failed, so the run cannot claim success. Budget overruns fail at every level.
- **Untracked-file diffs** — `collect_unified_diff()` appends untracked files as synthetic create hunks, since plain `git diff` omits exactly where an agent's new code lives.
- **`loop discipline` command group** — `charter`, `check` (non-zero exit on failure, CI-ready), `journal`.
- [docs/discipline.md](docs/discipline.md) and 11 unit tests covering parsing, each gate, strict promotion, scope claims and diff shapes. Engine integration is soft-fail: a malformed note can never take down a run that would otherwise verify.

## 0.1.3 — 2026-08-07

### Added (context engineering plane)

Two abstractions, both deterministic, both host-native — no second model API bill.

- **Context as a variable** (`uloop/context/variables.py`) — large artifacts (test logs, schema dumps, research output) are stored once in `.loop/context/vars/` and injected into prompts as `@ctx:name` **handles plus a one-line preview**, not as bytes. The host queries recursively with `loop context peek NAME --head/--tail/--lines A:B/--grep RE -C N`. Hard caps: 4 MB per artifact (truncated with an explicit marker, never silently), 32 KB per peek, coldest-first eviction via `loop context prune --budget-mb`. Names are validated against traversal and shell metacharacters.
- **Durable context files** (`uloop/context/files.py`) — project-local Markdown notes with front matter (`kind`, `scope`, `confidence`, `evidence`, `uses`) under `.loop/context/`. Selection is deterministic (confidence + scope match + goal keyword overlap), so the same goal always compiles the same prompt. Injected as data under a header instructing the host to trust its own observation over a stale note, and screened for prompt-injection shapes before use.
- **Evidence-gated self-improvement** (`uloop/context/learn.py`) — context edits are proposed **only from runs the deterministic verification plane passed**; a self-reported success produces zero proposals. Edits are append-only single bullets (≤400 chars, ≤3 per run), journalled to `.loop/context/JOURNAL.jsonl` with run id and evidence, auto-applied only at autonomy L3, and revertible with `loop context revert`. A repeated lesson raises confidence instead of duplicating a line. No model call happens anywhere in this path.
- **`loop context` command group** — `ls`, `put`, `peek`, `rm`, `prune`, `add`, `show`, `learn`, `journal`, `revert`.
- **Engine integration** — a context-selection phase before bounded execution and a learning phase during reporting, both **soft-fail**: a missing or malformed context file can never take down a run that would otherwise verify.
- [docs/context-engineering.md](docs/context-engineering.md) and 48 unit tests covering caps, traversal, determinism, injection screening, the evidence gate, provenance, and revert.

## 0.1.2 — 2026-08-07

### Fixed (readiness honesty)

- **Score inflation** — `compute_readiness` summed categories whose designed maxima exceeded 100 and then clipped with `min(100, total)`. A project with **zero** security tooling could still report 99/100 and pass the `l3_min_readiness` gate for unattended runs. The score is now normalized against an explicit `CATEGORY_WEIGHTS` table, and every category value is clamped to its own weight.
- **Install-layout path resolution** — `resume`, `parallel_engine`, `multi_agent`, `skills`, and `design_pipeline` checks resolved paths through `parents[3] / "src" / "uloop"`, which only exists in a source checkout. Installed wheels silently scored 0 on real features. Paths now resolve from the package directory, with repo-only checks (`README.md`, `tests/`) falling back to distribution metadata.
- **L3 security gate** — unattended autonomy is now withheld (with an explicit warning) unless at least one secret scanner is available, regardless of the numeric score.

### Added

- `CATEGORY_WEIGHTS` and `L3_MIN_SECURITY_SCORE` as public, inspectable constants.
- Regression tests covering weight normalization, the L3 security gate, and package-relative path resolution.
- Dependabot config and a feature-request issue template.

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
