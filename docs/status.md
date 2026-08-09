# Current status

Version: **0.2.0**. Last verified: 2026-08-08 against the tree in this repository.

## Verified

| Check | Command | Result |
|-------|---------|--------|
| Lint | `ruff check .` | clean |
| Tests | `pytest -q` | 472 passed, 0 failed in an unrestricted local git environment |
| Packaging | `python -m build && twine check dist/*` | wheel + sdist valid |
| Installed-layout readiness | `.github/scripts/check_wheel_readiness.py` | passes from a wheel, no `src/` present |
| CLI smoke | `loop --help`, `loop --version`, `loop doctor` | ok |
| Evolution lifecycle | `tests/test_evolution.py` | provenance, quarantine, benchmark gate, promotion and drift-safe rollback pass |
| Knowledge graph, real repo | `loop graph build --local` on this tree | 1,657 concepts / 3,914 relations, then `query` / `explain` / `path` / `brief` all answered |

## Known environment limitation

About 90 tests drive real `git` repositories (worktree safety, run
export/import, verifier redaction, acceptance flows). In sandboxes that block
`git add`, those tests cannot run. They now **skip with an explicit reason**
instead of erroring, so a restricted environment yields a clean run rather
than a misleading wall of failures. Full coverage requires an environment with
unrestricted `git` — which is what CI uses on Ubuntu and Windows for Python
3.11, 3.12 and 3.13.

## Honest capability boundaries

- Secret redaction in run export and verifier evidence is pattern-based
  best-effort, not a complete secret scanner.
- Optional scanners (Semgrep, Gitleaks, Trivy) are used only when present on
  `PATH`; absence is reported as unavailable, never as a pass.
- `stop` from the Control Room is **cooperative**: the agent honours it at its
  next phase boundary poll. It is not a `SIGKILL`.
- The dashboard bridge is fail-open by design: if the control plane is
  unreachable it disables itself after 3 failures rather than blocking a run.
- L3 (unattended) autonomy is withheld when no secret scanner is detected.
- The built-in knowledge-graph extractor is **lexical (regex), not AST**. It is
  a floor so the plane has no hard dependency; `graphify` on `PATH` is used
  automatically and is more precise. Precision is always disclosed by
  `loop graph status` and in the injected prompt section, and symbol names that
  are not globally unique are left unlinked rather than guessed.
- Agent Zero, Hermes and OpenClaw adapters are intentionally conservative:
  installed binaries are detected, but unknown headless invocation contracts
  remain prompt-file handoffs instead of guessed commands.
- Evolution can stage candidates automatically after verified runs. It cannot
  silently promote them; prompt/routing changes cannot self-activate in 0.2.

## Not planned

- No second model API key path in the default mode — host-native is the point.
- No unbounded self-authored skills; learned behavior stays evidence-gated,
  benchmarked, journalled and rollbackable.
