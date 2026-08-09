"""Knowledge Graph plane — a queryable map of the project, for *every* host.

Graphify (https://github.com/Graphify-Labs/graphify) builds an excellent
tree-sitter, LLM-free knowledge graph of a repository. Its distribution model,
however, is a per-assistant skill file: `skill.md` for Claude Code, plus a
hand-maintained `skill-codex.md`, `skill-gemini.md`, `skill-aider.md`, and so
on. Whichever host is not in that list does not get the graph, and none of the
hosts get it *inside a governed loop*.

Universal Loop already owns the two things that fixes:

1. a host registry that speaks to 15+ agent CLIs through one adapter contract, and
2. a single prompt compiler with a deterministic token budget.

So the graph is treated here as a **plane**, not a skill: OpenLoop loads (or
builds) the graph once, derives a small evidence-tagged briefing from it, and
the compiler injects that briefing into the bounded prompt for *any* host. A
host that cannot read skill files still gets the graph; a host that can also
gets query instructions.

Design invariants:

* **No new hard dependency.** ``graphify`` is used when present; otherwise a
  dependency-free local extractor produces the same graph shape.
* **No LLM.** Every edge here is derived from source text, deterministically.
* **Provenance is preserved.** Each edge keeps its ``EXTRACTED`` / ``INFERRED``
  confidence tag, so a host can tell what was read from what was resolved.
* **Bounded.** The injected briefing is token-capped before it reaches the
  prompt budget, so the graph can never crowd out correctness-bearing sections.
"""

from uloop.graph.discover import (
    GraphSource,
    build_graph,
    discover_graph,
    load_graph,
)
from uloop.graph.model import Edge, KnowledgeGraph, Node
from uloop.graph.render import GraphBriefing, render_briefing
from uloop.graph.skill import GRAPH_SKILL_NAME, render_graph_skill

__all__ = [
    "GRAPH_SKILL_NAME",
    "Edge",
    "GraphBriefing",
    "GraphSource",
    "KnowledgeGraph",
    "Node",
    "build_graph",
    "discover_graph",
    "load_graph",
    "render_briefing",
    "render_graph_skill",
]
