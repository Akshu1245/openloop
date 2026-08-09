"""One graph skill, projected to every host — instead of one file per assistant.

Graphify's repository carries `skill.md`, `skill-codex.md`, `skill-gemini.md`,
`skill-aider.md`, `skill-copilot.md`, `skill-opencode.md`, `skill-kilo.md`,
`skill-trae.md` … a hand-maintained variant per assistant, each restating the
same instructions in that host's dialect. New assistants are unsupported until
someone writes another file.

Universal Loop already normalises host differences in one place: the host
registry plus `hosts/skill_projection.py`, which writes a small, task-scoped
skill set into an isolated per-run host home. So the graph needs exactly one
skill body here, and the existing projection machinery delivers it to whichever
host is driving the run. Hosts with no skill mechanism at all still get the
graph, because `graph/render.py` injects the briefing straight into the prompt.
"""

from __future__ import annotations

GRAPH_SKILL_NAME = "project-knowledge-graph"

_BODY = """---
name: project-knowledge-graph
description: Query the project's knowledge graph instead of grepping through files.
---

# Project knowledge graph

This project has a knowledge graph: every concept (symbol, file, document,
rationale note) is a node, and every relation between them is an edge tagged
with its provenance.

- `EXTRACTED` — read directly out of the source. Trust it.
- `INFERRED` — resolved by the graph builder. Verify before you rely on it.

## Use it before you search

```bash
loop graph query "how does the run budget get enforced?"   # scoped subgraph
loop graph explain "PromptCompiler"                        # one concept, all relations
loop graph path "HostTask" "BudgetReport"                  # how two things connect
loop graph status                                          # size, generator, precision
```

Each command is offline, read-only and deterministic. A scoped subgraph is far
cheaper than reading whole files, and it surfaces relations — callers, importers,
implementations — that a text search cannot see.

## Rules

1. Start with `loop graph query` for any question about structure, ownership or
   blast radius. Read files only once the graph has told you *which* files.
2. Treat `INFERRED` edges as leads, not facts. Confirm them in the source before
   changing behaviour that depends on them.
3. If a concept is missing from the graph, say so. Do not conclude it does not
   exist — the graph may be stale. Rebuild with `loop graph build`.
4. Never present a graph answer as verification. The graph tells you where to
   look; only tests and checks tell you whether you are right.
5. Stay inside the declared file scope for this task even when the graph shows
   tempting neighbours outside it.
"""


def render_graph_skill() -> str:
    """The single, host-neutral skill body for the graph plane."""
    return _BODY
