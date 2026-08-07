# Phase 4 — Open AEO (complete)

## What was built

`src/uloop/aeo/` — answer-engine optimization auditing, stdlib only,
building on the same static-output approach as Phase 3 SEO.

- **models.py** — AeoFinding, AeoCheckResult, QuestionBlock, PageAeoAudit, AeoReport
- **engine.py** — heading/answer section parser + 6 concrete checks

## Checks implemented

| Check | Catches |
|---|---|
| question_coverage | site has too few question-shaped headings for answer engines to quote |
| direct_answers | question with no answer; answer too short; **answer not self-contained**; opening sentence too long |
| faq_schema_parity | **FAQ schema declaring questions not visible on the page** (critical) |
| entity_clarity | business name absent from pages; no Organization/LocalBusiness schema |
| provenance | no visible date; no author/organization attribution |
| semantic_headings | vague headings ("Welcome", "Info", "More") |

## The two properties that matter most

**1. Self-containment.** An answer engine quotes a passage in isolation.
"It covers most of the city" is useless when extracted — the reader has
no idea what "it" is. The engine detects answers opening with pronouns or
deictic references ("It", "This", "We", "Here", "Above") and flags them
with a concrete rewrite instruction: name the subject.

**2. FAQ schema parity is a fabrication guard.** Marking up a question
that does not appear in visible page content violates search engine
guidelines and is the AEO equivalent of inventing evidence. Any schema
question with no matching visible heading is a CRITICAL finding.
Comparison is case- and question-mark-insensitive so legitimate markup
is not falsely flagged.

**Provenance is presence-only, and says so.** The audit checks whether a
date and author attribution exist. It cannot verify that either is
truthful, and the remediation text explicitly says "Never invent one" /
"Never fabricate authorship" — enforced by a test that asserts those
phrases are present.

**Unmeasurable checks are SKIPPED, never PASS.** Whether an answer engine
actually cites the content cannot be determined offline (or reliably
predicted at all), and full schema.org property validation needs an
external validator. Both are reported as SKIPPED with reasons.

## CLI (from the handwritten note)
```
loop aeo audit <build-dir> [--subject-name "Acme Construction"]
                           [--require-provenance] [--fail-on-blocking]
loop aeo report <report-id>
```

## Verified by running it
Against a page whose FAQ schema claimed "Do you offer free inspections?"
while the page only contained "How much does roofing cost?", the audit
correctly returned CRITICAL faq_schema_parity. It also caught the
non-self-contained answer "It covers most of the city", the vague
"Welcome" heading, missing Organization schema, and missing provenance —
correctly severity-ordered, with both live-only checks SKIPPED.
`--fail-on-blocking` exits 1, so AEO works as a real verification gate.

## Results
- **267 passed**, 0 failed (was 230) — 37 new AEO tests
- Coverage 75.76% (gate 70%)
- `ruff check src tests scripts`: clean
- `python -m build`: succeeds

## Honest limits
- **Static output only.** JavaScript-rendered content is invisible; audit
  the rendered SSG/SSR build, not the SPA shell.
- **Question detection is heuristic** — a question-word opener or a
  trailing "?". A question phrased as a statement heading is missed.
- **Self-containment is a heuristic**, not comprehension. It catches the
  common pronoun-opener failure; it cannot judge whether an answer is
  actually correct or complete.
- **No schema.org property validation** — JSON-LD is parsed and
  type-checked; required-property validation needs an external validator.
- **No answer-engine testing.** Nothing here proves any AI system will
  cite the content. That is explicitly SKIPPED, not estimated.
