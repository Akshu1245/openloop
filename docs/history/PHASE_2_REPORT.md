# Phase 2 — Open Research (complete)

## What was built

A source-grounded research subsystem with no mandatory third-party
service. `src/uloop/research/`:

- **models.py** — Source, Claim, ConflictNote, ResearchReport with
  enforced citation rules
- **providers.py** — pluggable backends: SearXNG (self-hosted),
  LocalDocumentProvider (offline / client files), NullProvider (honest
  no-op)
- **engine.py** — deterministic query planning, URL deduplication,
  source classification, authority ranking, corroboration-based
  confidence

## The properties that matter

**A claim cannot launder itself into fact.** Pydantic validators enforce:
- `VERIFIED` requires >= 2 sources, and the engine only grants it when
  those sources are on **independent hosts** — two pages on one domain
  stay `SUPPORTED`. This is the single most common way research pipelines
  manufacture false confidence.
- `SUPPORTED` requires >= 1 source
- `ASSUMED` is the only level allowed zero sources — it exists to record
  "a human must confirm this", not to smuggle guesses through

**Only sourced claims are publishable.** `report.publishable_claims()`
returns VERIFIED + SUPPORTED only. INFERRED and ASSUMED go to
`needs_confirmation()`, which maps directly to the content agent's
`[CLIENT TO CONFIRM: ...]` rule from Phase B.

**Provider outage != no evidence.** If no backend is available, the
engine raises `ProviderUnavailableError` and the CLI exits 2 with
actionable guidance. It never returns an empty result set that looks like
"we searched and found nothing."

**Deduplication is real.** URLs normalize across `www.`, trailing
slashes, fragments, case, and tracking params (`utm_*`, `gclid`,
`fbclid`, `ref`) — while preserving meaningful query params.

**Ranking is a transparent heuristic, not a truth claim.** `.gov`/`.edu`/
standards bodies and the client's own domain rank primary; known
directory/listicle hosts (JustDial, Pinterest, etc.) are demoted to
aggregator. Weights are in one small table and tunable.

**Conflicts are recorded, not resolved.** `record_conflict()` preserves
both positions rather than silently picking one.

## CLI (from the handwritten note)
```
loop research "<topic>" [--question "..."] [--subject-domain acme.in]
loop sources <report-id>
```
Config: `research.searxng_url`, `research.local_documents`,
`research.max_queries`, `research.results_per_query`,
`research.max_sources`, `research.reports_dir`.

## Verified by running it
- No provider configured -> exit 2 with setup guidance (not a fake empty report)
- Local documents present -> real report written to `.loop/research/<id>.json`
- `loop sources <id>` renders sources + claims + conflicts
- Dedup collapsed `www`/trailing-slash/utm duplicates in a live run
- `.gov.in` and subject domain ranked primary; JustDial demoted to aggregator
- Two same-domain sources -> SUPPORTED; two independent hosts -> VERIFIED

## Results
- **199 passed**, 0 failed (was 169) — 30 new research tests
- Coverage 74.63% (gate 70%)
- `ruff check src tests scripts`: clean
- `python -m build`: succeeds

## Honest limits
- **No page-content fetching.** Sources come from search snippets. There
  is no full-text retrieval, so claims rest on snippets plus whatever the
  local documents contain.
- **No arXiv / Crossref / Semantic Scholar adapters yet.** The provider
  protocol makes them straightforward to add; they are not written.
- **SearXNG path is untested against a live instance** — no SearXNG
  server in this build environment. The HTTP/JSON handling is
  unit-testable only. Verify locally before relying on it.
- **Authority scoring is a heuristic**, not a quality judgment. A
  high-scoring source can still be wrong.
- Claims are currently assessed programmatically via `assess_claim()`;
  the research *agent* is not yet auto-invoking this during a job run —
  that wiring belongs with the SEO/AEO phases that consume it.
