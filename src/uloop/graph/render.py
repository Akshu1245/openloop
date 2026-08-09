"""Rendering the graph into a bounded prompt section for any host.

This is the part that makes the graph *host-agnostic*. Graphify ships a separate
markdown skill per assistant and relies on that assistant reading it, choosing
to run a CLI, and interpreting the output. That works for Claude Code and the
handful of hosts with a hand-written variant, and not at all for the rest.

Here the graph is instead pre-answered against the bounded task and rendered
into the prompt the compiler already builds for *every* host. Two consequences:

* A host with no skill support, no tool calls and no shell still receives the
  architectural map, because it arrives as prose in its prompt.
* A host that *can* shell out additionally gets the query commands, so it can go
  deeper on demand instead of having the whole graph pasted in.

The briefing is hard-capped in tokens before it ever reaches
``enforce_prompt_budget``, so the graph is a bounded contributor to prompt cost
rather than an unbounded one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from uloop.context.budget import estimate_tokens
from uloop.graph.model import EXTRACTED, KnowledgeGraph, Node

#: Ceiling for the injected section. The prompt budget defaults to 24k tokens and
#: the graph is supplemental context, so ~6% of the window is a fair share.
DEFAULT_BRIEFING_TOKENS = 1_400

SECTION_TITLE = "Project knowledge graph (evidence-tagged)"


@dataclass
class GraphBriefing:
    """The rendered section plus the accounting needed for evidence."""

    section: str
    tokens: int
    generator: str
    precision: str
    node_count: int
    edge_count: int
    focus: list[str] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "tokens": self.tokens,
            "generator": self.generator,
            "precision": self.precision,
            "nodes": self.node_count,
            "edges": self.edge_count,
            "focus": self.focus,
            "truncated": self.truncated,
        }


def _describe(graph: KnowledgeGraph, node: Node, *, limit: int = 4) -> str:
    """One line for a node: what it is, where it lives, what it touches."""
    bits: list[str] = [f"`{node.label}`"]
    if node.kind and node.kind != "concept":
        bits.append(f"({node.kind})")
    if node.file:
        bits.append(f"— {node.location}")
    rels: list[str] = []
    for edge, direction in graph.neighbours(node.id)[: limit * 3]:
        other_id = edge.target if direction == "->" else edge.source
        other = graph.nodes.get(other_id)
        if other is None or other.id == node.id:
            continue
        arrow = "→" if direction == "->" else "←"
        tag = "" if edge.confidence == EXTRACTED else "?"
        rels.append(f"{arrow}{edge.relation}{tag} {other.label}")
        if len(rels) >= limit:
            break
    if rels:
        bits.append("· " + ", ".join(rels))
    return " ".join(bits)


def render_briefing(
    graph: KnowledgeGraph,
    *,
    focus: str = "",
    allowed_files: list[str] | None = None,
    precision: str = "lexical (regex)",
    max_tokens: int = DEFAULT_BRIEFING_TOKENS,
    include_commands: bool = True,
) -> GraphBriefing:
    """Build the prompt section for ``graph``, scoped to ``focus``.

    ``focus`` is normally the bounded task text: the graph is queried with it so
    the host receives the relevant subgraph rather than a whole-repo dump. Files
    in ``allowed_files`` are boosted, because a surgical scope is the strongest
    available signal for what the host actually needs to understand.
    """
    if graph.is_empty:
        return GraphBriefing("", 0, graph.generator, precision, 0, 0)

    stats = graph.stats()
    lines: list[str] = [
        f"## {SECTION_TITLE}",
        "",
        (
            f"A local, LLM-free map of this project: **{stats['nodes']} concepts**, "
            f"**{stats['edges']} relations** ({stats['extracted_edges']} read directly from "
            f"source, {stats['inferred_edges']} resolved). Generator: `{graph.generator}` "
            f"— {precision}. Relations marked `?` are inferred, so verify them before "
            "relying on them."
        ),
        "",
    ]

    focus_labels: list[str] = []

    scoped: list[Node] = []
    if focus:
        scoped = [node for node, _ in graph.query(focus, limit=14)]
    for rel in allowed_files or []:
        node = graph.resolve(rel)
        if node is not None and node not in scoped:
            scoped.insert(0, node)

    if scoped:
        lines.append("**Concepts relevant to this task**")
        for node in scoped[:14]:
            lines.append(f"- {_describe(graph, node)}")
            focus_labels.append(node.label)
        lines.append("")

    gods = [n for n in graph.god_nodes(6) if n.label not in focus_labels]
    if gods:
        lines.append("**Highest-traffic concepts (everything flows through these)**")
        for node in gods:
            lines.append(f"- {_describe(graph, node, limit=3)}")
        lines.append("")

    if include_commands:
        lines += [
            "**Query the graph instead of grepping.** These are read-only and offline:",
            "",
            "```bash",
            'loop graph query "<plain-language question>"   # scoped subgraph',
            'loop graph explain "<concept>"                  # one node + all its relations',
            'loop graph path "<A>" "<B>"                     # how two things connect',
            "```",
            "",
            (
                "Prefer these over broad file reads: a scoped subgraph costs a fraction of the "
                "tokens and shows relations a text search cannot see. If a needed concept is "
                "absent from the graph, say so rather than assuming it does not exist."
            ),
            "",
        ]

    section = "\n".join(lines).rstrip() + "\n"
    tokens = estimate_tokens(section)
    truncated = False
    if tokens > max_tokens:
        # Trim whole bullet lines from the end of the body, never the header or
        # the commands, so the section stays coherent at any budget.
        head = lines[:4]
        body = lines[4:]
        while body and estimate_tokens("\n".join(head + body)) > max_tokens:
            body.pop(len(body) // 2 if len(body) > 8 else 0)
            truncated = True
        section = "\n".join(head + body).rstrip()
        section += "\n\n*[uloop: graph briefing trimmed to its token cap — run `loop graph query` for more]*\n"
        tokens = estimate_tokens(section)

    return GraphBriefing(
        section=section,
        tokens=tokens,
        generator=graph.generator,
        precision=precision,
        node_count=stats["nodes"],
        edge_count=stats["edges"],
        focus=focus_labels,
        truncated=truncated,
    )
