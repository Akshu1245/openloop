# Phase B — Agent prompt hardening (complete)

## The problem this fixed

All 12 agent roles shared one ~280-character boilerplate body with the
purpose string swapped in:

> "You are the {role} in Open Loop. {purpose} Stay within the assigned
> job, use only permitted tools and paths, preserve uncertainty, and
> return structured evidence. Never claim completion without verification."

Structurally valid, but not expert guidance. The YAML metadata was
already good; the prompts were placeholders.

## What changed

Each of the 12 roles now has a genuinely distinct ~2,300-character expert
prompt with a consistent structure:

- **Operating procedure** — numbered, concrete steps for that discipline
- **Output contract** — exact files and sections the agent must produce
- **Refuse to** — hard limits specific to the role
- **Universal rules** — shared across all agents: stay in scope, never
  invent client facts, original work only, mark `[verified]`/`[inferred]`/
  `[assumed]`, no unverified completion claims, report blockers early

Structure follows conventions common to well-regarded MIT-licensed
subagent collections (0xfurai/claude-code-subagents, VoltAgent/
awesome-claude-code-subagents, wshobson/agents). **Text is written for
Open Loop, not copied from them.**

## Notable role-specific safeguards

- **reviewer_agent** — explicitly independent and skeptical; reads the
  brief before any implementation or completion claim; must verify claims
  rather than trust them; verdict is APPROVED or REJECTED, with
  "approved with concerns" ruled out as a non-verdict
- **content_agent** — may never invent credentials, statistics,
  testimonials, or guarantees; must emit `[CLIENT TO CONFIRM: <fact>]`
  markers instead
- **seo_agent** — never promises rankings; no structured data for content
  not visible on the page
- **security_agent** — defensive review only; refuses offensive tooling
  and exploits; must re-verify after remediation
- **testing_agent** — must show real command output, not summaries; must
  state what it did NOT test
- **research_agent** — every claim cited with source, date, and
  primary/secondary status; conflicts presented, not silently resolved

## Files
- Added `scripts/write_agent_prompts.py` (regenerates bodies, preserves front matter)
- Rewrote all 12 `src/uloop/agent_defs/*.md` bodies
- Added `tests/test_agent_prompts.py` — 12 quality-gate tests

The tests make boilerplate regression detectable: they enforce minimum
prompt length, distinctness, presence of all three sections, and the
universal safety rules in every role.

## Results
- **169 passed**, 0 failed (was 157)
- Coverage 74.70% (gate 70%)
- `ruff check src tests scripts`: clean
- Verified a compiled job goal carries the expert prompt end to end
  (2,849 chars including role, brief, write scope, and ground rules)

## Still not built (phases 2–5)
Open Research, Open SEO, Open AEO, security orchestration + SBOM,
parallel execution + merge-back. Prompts now describe what those agents
should do; the tools behind them do not exist yet.
