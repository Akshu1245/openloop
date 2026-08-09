# Knowledge Graph plane

*Added in v0.1.9.*

A queryable map of the project, delivered to **every** agent host — not just the
ones somebody wrote a skill file for.

## Why this exists

[graphify](https://github.com/Graphify-Labs/graphify) (Apache-2.0 / MIT,
© Safi Shamsi) builds an excellent knowledge graph of a repository: tree-sitter
AST parsing, no LLM, no embeddings, every edge tagged `EXTRACTED` or `INFERRED`.
It is the best local code-graph tool we evaluated.

Its *distribution* model is the limitation. The graph reaches an assistant
through a hand-maintained markdown skill per assistant — `skill.md`,
`skill-codex.md`, `skill-gemini.md`, `skill-aider.md`, `skill-copilot.md`,
`skill-kilo.md`, `skill-trae.md`, and so on. Three consequences:

1. An assistant nobody has written a file for gets nothing.
2. An assistant with no skill mechanism at all gets nothing.
3. Even where it works, the graph arrives as a *suggestion* the model may ignore,
   with no token accounting and no place in a governed loop.

Universal Loop already solves exactly that class of problem: one host registry
speaking to 15+ agent CLIs, and one prompt compiler with a deterministic token
budget. So the graph is modelled here as a **plane**, not a skill.

## How it works

```
graphify-out/graph.json ──┐
.loop/graph/graph.json ───┼─→ KnowledgeGraph ─→ briefing ─→ prompt compiler ─→ ANY host
local extractor ──────────┘        (queries)      (capped)      (budgeted)
```

1. **Source selection** (`graph/discover.py`) — most precise available graph
   wins: explicit path / `ULOOP_GRAPH_JSON`, then `graphify-out/graph.json`,
   then OpenLoop's own cache at `.loop/graph/graph.json`.
2. **Building** (`loop graph build`) — shells out to `graphify` when it is on
   PATH. If it is absent, fails, or subprocesses are forbidden, a
   dependency-free lexical extractor produces the same graph shape.
3. **Querying** (`graph/model.py`) — `query`, `explain`, `path`, `god_nodes`.
   All deterministic traversals; no model call, no network.
4. **Injection** (`graph/render.py`) — the graph is pre-answered against the
   bounded task and rendered as a prompt section. Every host receives it,
   including hosts with no skills, no tools and no shell.
5. **Budgeting** — the briefing is capped at ~1,400 tokens, and the section is
   **first in `TRIM_ORDER`**, so under prompt pressure the graph is sacrificed
   before anything correctness-bearing.

## Honesty properties

These are load-bearing, not decoration:

- **Provenance survives the whole pipeline.** `EXTRACTED` (read directly from
  source) and `INFERRED` (resolved) reach the host prompt, where inferred
  relations are marked `?` and the host is told to verify them.
- **Precision is always disclosed.** `loop graph status` reports the generator
  and whether the graph is AST-precise (`graphify`) or lexical (`uloop-local`).
  A host is never misled about what it is reading.
- **The graph never verifies anything.** It says where to look. Only tests and
  deterministic checks decide whether the work is correct — the skill body says
  so explicitly.
- **Soft-fail by construction.** A missing, stale or corrupt graph degrades the
  prompt; it never fails a run that would otherwise verify. A malformed
  `graph.json` is treated as "no graph".

## The local extractor

The floor, so the plane never has a hard dependency that can fail to build:

| Edge | Provenance | Basis |
|---|---|---|
| `declares` | `EXTRACTED` | file literally declares the symbol |
| `documents` | `EXTRACTED` | `NOTE:` / `WHY:` / `ADR:` comment in the file |
| `depends_on` | `EXTRACTED` | import specifier appears in the file |
| `imports` | `INFERRED` | specifier resolved to a file in this repo |
| `references` | `INFERRED` | a globally unique symbol name appears in the file |

~16 languages by extension; vendored trees (`node_modules`, `.venv`, `dist`, …)
are skipped; files over 512 KB and repos over 4,000 files are capped. Symbol
names that are not globally unique are deliberately **not** linked — guessing
would manufacture false edges, which is worse than a sparser graph.

This is not parity with a real AST pass and does not claim to be. Install
`graphify` and OpenLoop uses it automatically.

## Commands

```bash
loop graph build                  # graphify if installed, else local pass
loop graph build --local          # force the built-in extractor
loop graph status                 # size, generator, precision, provenance split
loop graph query "how is the budget enforced?"
loop graph explain "enforce_prompt_budget"
loop graph path "HostTask" "BudgetReport"
loop graph brief --focus "<task>" # the exact section injected into host prompts
loop graph skill                  # the one host-neutral SKILL.md
```

Every command supports `--json` for machine consumption, and `--graph` to point
at a specific `graph.json`.

## One skill instead of N

`loop graph skill` emits a single host-neutral `SKILL.md`, which the existing
per-run projection (`hosts/skill_projection.py`) delivers into whichever host
home the run is driving. No assistant is named anywhere in the body — that is
asserted by a test.

## Attribution

The `graph.json` format read here is graphify's (NetworkX node-link), and the
`EXTRACTED` / `INFERRED` provenance vocabulary is theirs. No graphify code is
vendored: this is an interoperating reader plus an independent fallback
extractor. graphify is dual-licensed Apache-2.0 / MIT, © Safi Shamsi.
