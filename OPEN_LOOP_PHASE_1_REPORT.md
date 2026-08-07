# Open Loop Phase 1 build report

## Implemented

- Provider-neutral specialized agent definitions stored as editable Markdown.
- Twelve roles covering requirements, research, architecture, design, content, frontend, SEO, AEO, testing, security, independent review, and release.
- Discovery-question generation that refuses to invent missing client facts.
- A deterministic website-delivery task graph.
- Durable task graph and job persistence in `.loop/jobs.db`.
- Dependency-aware ready-job selection.
- Conservative write-scope conflict prevention.
- CLI commands for orchestration, team inspection, graph inspection, job inspection, cancellation, retry, and ready-job previews.
- Optional open-source integration catalog without mandatory third-party orchestration dependencies.
- Six focused orchestration tests, all passing in the review sandbox.

## Not yet implemented

- Concurrent execution of multiple jobs.
- Dedicated Git worktree per job.
- Compiling agent role + job into a native host prompt.
- Automatic dispatch to Codex, Gemini, JCode, OpenCode, Claude Code, or other hosts.
- Independent merge/review gates for completed jobs.
- Full SearXNG research adapter.
- Lighthouse/Playwright SEO and browser adapters.
- AEO audit engine.
- Unified security finding normalization and SBOM workflow.
- Client-facing final report aggregation across all jobs.

## Verification

`python -m pytest -q tests/test_orchestration.py`: 6 passed.

The complete existing suite could not be rerun in the sandbox because its package mirror did not provide the declared build dependency `setuptools>=68`, and `structlog` was not preinstalled. This is an environment limitation, not a claimed full-suite pass.
