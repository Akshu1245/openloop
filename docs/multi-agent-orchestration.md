# Open Loop multi-agent orchestration

## Goal

Open Loop accepts an outcome-oriented client brief, asks only the missing discovery questions, creates a durable task graph, assigns bounded jobs to specialized roles, and later dispatches those jobs to whichever authenticated coding host is available. Codex, Gemini, Claude Code, JCode, OpenCode, and future hosts are execution workers; none owns the orchestration state.

## Implemented in this phase

- Twelve editable role definitions copied to `.loop/agents/`.
- Structured discovery questions for business websites.
- A deterministic website delivery graph covering requirements, research, architecture, design, content, frontend, SEO, AEO, testing, security, independent review, and release.
- Durable `task_graphs` and `jobs` tables in `.loop/jobs.db`.
- Dependency-aware scheduling.
- Conservative file-scope overlap prevention.
- Job inspection, cancellation, retry, and ready-job preview commands.
- An optional integration catalog. The core has no dependency on a third-party agent framework.

## Commands

```powershell
loop team list
loop team inspect frontend_engineer

loop orchestrate `
  --goal "Build a premium construction company website" `
  --business-name "Example Construction" `
  --industry "commercial construction" `
  --services "Design-build,Renovation,Project management" `
  --target-audience "Property owners and developers" `
  --visual-direction "premium industrial" `
  --pages "Home,Services,Projects,About,Contact" `
  --reference "https://example.com"

loop graph <graph-id>
loop jobs list --graph <graph-id>
loop jobs ready <graph-id>
loop jobs inspect <job-id>
loop integrations
```

If required brief fields are missing, `loop orchestrate` stores an `awaiting_answers` graph and prints the exact questions. It does not invent client facts.

## Deliberate boundary

This phase creates and persists jobs but does not yet run multiple jobs concurrently. The next execution layer must:

1. create a dedicated worktree per job;
2. compile each role and job into a bounded host prompt;
3. invoke the selected existing host authentication;
4. persist host evidence on the job;
5. verify and repair each job independently;
6. merge only after independent review;
7. reject overlapping or conflicting changes;
8. produce one final client-facing report.

Keeping this boundary explicit prevents a planning scaffold from being misrepresented as a working multi-agent executor.

## Open-source accelerators

The native job graph remains the source of truth. Optional adapters can accelerate specific capabilities:

- SearXNG for a self-hosted research search API.
- Lighthouse for performance, accessibility, and SEO evidence.
- Playwright and axe-core for browser and accessibility verification.
- Gitleaks, Semgrep, Trivy, Syft, and OSV-Scanner for defensive security and SBOM workflows.
- Ollama for optional local models.
- MCP and A2A for interoperability.
- Microsoft Agent Framework may be supported as an optional workflow bridge, not as a required runtime.

All optional tools must be capability-probed and reported as unavailable rather than silently skipped.
