"""Host-agnostic knowledge-graph model and deterministic queries.

The on-disk format read here is the node-link JSON that graphify writes to
``graphify-out/graph.json`` (a NetworkX node-link dump). The loader is
deliberately tolerant: field names have drifted across graphify versions
(``edges`` vs ``links``, ``kind`` vs ``type``, ``file`` vs ``source_file``) and
a strict reader would turn a cosmetic upstream rename into a hard failure of
the loop. Unknown keys are preserved in ``extra`` rather than discarded.

Nothing in this module calls a model or the network. Every query is a plain
graph traversal, so results are reproducible and cheap enough to run inside a
prompt-compilation path.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Edge provenance tags, mirroring graphify's own vocabulary.
EXTRACTED = "EXTRACTED"
INFERRED = "INFERRED"

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    return str(value)


def _first(mapping: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


@dataclass
class Node:
    """One concept in the graph: a symbol, file, document or decision."""

    id: str
    label: str
    kind: str = "concept"
    file: str | None = None
    line: int | None = None
    community: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def location(self) -> str:
        if self.file and self.line:
            return f"{self.file}:{self.line}"
        return self.file or "—"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Node:
        node_id = _as_str(_first(data, ("id", "node_id", "name", "label")))
        if not node_id:
            raise ValueError("graph node is missing an id")
        line = _first(data, ("line", "lineno", "start_line"))
        community = _first(data, ("community", "cluster"))
        known = {
            "id",
            "node_id",
            "name",
            "label",
            "kind",
            "type",
            "node_type",
            "file",
            "source_file",
            "path",
            "line",
            "lineno",
            "start_line",
            "community",
            "cluster",
        }
        return cls(
            id=node_id,
            label=_as_str(_first(data, ("label", "name", "id")), node_id),
            kind=_as_str(_first(data, ("kind", "type", "node_type"), "concept"), "concept"),
            file=_as_str(_first(data, ("file", "source_file", "path")), "") or None,
            line=int(line)
            if isinstance(line, (int, float, str)) and _as_str(line).isdigit()
            else None,
            community=int(community) if isinstance(community, (int, float)) else None,
            extra={k: v for k, v in data.items() if k not in known},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "file": self.file,
            "line": self.line,
            "community": self.community,
        }


@dataclass
class Edge:
    """A directed, provenance-tagged relation between two nodes."""

    source: str
    target: str
    relation: str = "relates_to"
    confidence: str = EXTRACTED

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Edge:
        source = _as_str(_first(data, ("source", "from", "src", "u")))
        target = _as_str(_first(data, ("target", "to", "dst", "v")))
        if not source or not target:
            raise ValueError("graph edge is missing source/target")
        confidence = _as_str(
            _first(data, ("confidence", "provenance"), EXTRACTED), EXTRACTED
        ).upper()
        if confidence not in (EXTRACTED, INFERRED):
            confidence = INFERRED
        return cls(
            source=source,
            target=target,
            relation=_as_str(
                _first(data, ("relation", "type", "kind", "label"), "relates_to"), "relates_to"
            ),
            confidence=confidence,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "relation": self.relation,
            "confidence": self.confidence,
        }


@dataclass
class Hop:
    """One step of a path answer, carrying direction and provenance."""

    frm: str
    to: str
    relation: str
    confidence: str
    direction: str  # "->" following an edge, "<-" traversing it backwards

    def render(self) -> str:
        arrow = f"--{self.relation}-->" if self.direction == "->" else f"<--{self.relation}--"
        return f"{self.frm} {arrow} {self.to} [{self.confidence}]"


def _tokens(text: str) -> list[str]:
    """Split a plain-language question into comparable identifier tokens."""
    words: list[str] = []
    for raw in _WORD_RE.findall(text or ""):
        parts = _CAMEL_RE.sub(" ", raw.replace("_", " ")).split()
        words.append(raw.lower())
        words.extend(p.lower() for p in parts if len(p) > 2)
    seen: set[str] = set()
    out: list[str] = []
    for word in words:
        if word not in seen:
            seen.add(word)
            out.append(word)
    return out


#: Words that match half a codebase and so carry no ranking signal.
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "how",
        "does",
        "what",
        "where",
        "which",
        "this",
        "that",
        "from",
        "into",
        "when",
        "why",
        "code",
        "file",
        "files",
        "function",
        "class",
        "test",
        "tests",
        "add",
        "fix",
        "use",
        "using",
        "make",
    }
)


@dataclass
class KnowledgeGraph:
    """An in-memory, queryable project graph."""

    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    source_path: Path | None = None
    generator: str = "unknown"

    # ---------------------------------------------------------------- loading

    @classmethod
    def from_payload(
        cls, payload: dict[str, Any], *, source_path: Path | None = None, generator: str = "unknown"
    ) -> KnowledgeGraph:
        raw_nodes = payload.get("nodes") or []
        # NetworkX <= 3.1 wrote "links"; newer versions write "edges".
        raw_edges = payload.get("edges")
        if not isinstance(raw_edges, list):
            raw_edges = payload.get("links") or []

        graph = cls(
            source_path=source_path,
            generator=_as_str(payload.get("generator"), generator) or generator,
        )
        for item in raw_nodes:
            if not isinstance(item, dict):
                continue
            try:
                node = Node.from_dict(item)
            except ValueError:
                continue
            graph.nodes[node.id] = node
        for item in raw_edges:
            if not isinstance(item, dict):
                continue
            try:
                edge = Edge.from_dict(item)
            except ValueError:
                continue
            # An edge into a node the dump never declared is real information
            # (graphify emits these for externals); synthesise the endpoint
            # rather than dropping the relation.
            for endpoint in (edge.source, edge.target):
                if endpoint not in graph.nodes:
                    graph.nodes[endpoint] = Node(id=endpoint, label=endpoint, kind="external")
            graph.edges.append(edge)
        graph._reindex()
        return graph

    @classmethod
    def from_file(cls, path: Path) -> KnowledgeGraph:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            # ValueError, not TypeError: callers treat a malformed graph document
            # as "no graph" and catch ValueError for that whole class of failure.
            raise ValueError(f"{path} is not a graph document")  # noqa: TRY004
        return cls.from_payload(payload, source_path=Path(path))

    def to_payload(self) -> dict[str, Any]:
        return {
            "generator": self.generator,
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges],
        }

    # --------------------------------------------------------------- indexing

    def _reindex(self) -> None:
        self._out: dict[str, list[Edge]] = {}
        self._in: dict[str, list[Edge]] = {}
        for edge in self.edges:
            self._out.setdefault(edge.source, []).append(edge)
            self._in.setdefault(edge.target, []).append(edge)

    def _ensure_index(self) -> None:
        if not hasattr(self, "_out"):
            self._reindex()

    # ---------------------------------------------------------------- queries

    def __len__(self) -> int:  # pragma: no cover - trivial
        return len(self.nodes)

    @property
    def is_empty(self) -> bool:
        return not self.nodes

    def degree(self, node_id: str) -> int:
        self._ensure_index()
        return len(self._out.get(node_id, ())) + len(self._in.get(node_id, ()))

    def neighbours(self, node_id: str) -> list[tuple[Edge, str]]:
        """Every incident edge with the direction it was traversed in."""
        self._ensure_index()
        out: list[tuple[Edge, str]] = [(e, "->") for e in self._out.get(node_id, ())]
        out += [(e, "<-") for e in self._in.get(node_id, ())]
        return out

    def resolve(self, name: str) -> Node | None:
        """Find a node by id, then exact label, then case-insensitive, then substring.

        Ranking by degree on the fuzzy tiers means an ambiguous name resolves to
        the most connected candidate, which is the one a question about
        architecture almost always means.
        """
        if not name:
            return None
        if name in self.nodes:
            return self.nodes[name]
        needle = name.strip().lower()
        tiers: list[list[Node]] = [[], [], []]
        for node in self.nodes.values():
            label = node.label.lower()
            if label == needle:
                tiers[0].append(node)
            elif label.split(".")[-1].split("(")[0] == needle:
                tiers[1].append(node)
            elif needle in label or needle in node.id.lower():
                tiers[2].append(node)
        for tier in tiers:
            if tier:
                return max(tier, key=lambda n: (self.degree(n.id), -len(n.label)))
        return None

    def god_nodes(self, limit: int = 10) -> list[Node]:
        """Most-connected concepts: what everything in the project flows through."""
        ranked = sorted(self.nodes.values(), key=lambda n: (-self.degree(n.id), n.label))
        return [n for n in ranked if self.degree(n.id) > 0][:limit]

    def explain(self, name: str, *, limit: int = 20) -> dict[str, Any] | None:
        """Everything known about one concept, with provenance on each edge."""
        node = self.resolve(name)
        if node is None:
            return None
        incident = self.neighbours(node.id)
        connections = []
        for edge, direction in incident:
            other_id = edge.target if direction == "->" else edge.source
            other = self.nodes.get(other_id)
            connections.append(
                {
                    "direction": direction,
                    "node": other.label if other else other_id,
                    "relation": edge.relation,
                    "confidence": edge.confidence,
                }
            )
        connections.sort(key=lambda c: (c["confidence"] != EXTRACTED, c["node"]))
        return {
            "node": node.to_dict(),
            "degree": len(incident),
            "connections": connections[:limit],
            "truncated": max(len(connections) - limit, 0),
        }

    def path(self, source: str, target: str, *, max_hops: int = 6) -> list[Hop] | None:
        """Shortest undirected path, as directed provenance-tagged hops.

        Undirected because "how do these two things connect?" is a reachability
        question, not a dataflow one; the direction of each hop is preserved in
        the answer so the caller keeps the dataflow information anyway.
        """
        start = self.resolve(source)
        goal = self.resolve(target)
        if start is None or goal is None:
            return None
        if start.id == goal.id:
            return []
        self._ensure_index()
        previous: dict[str, tuple[str, Edge, str]] = {}
        seen = {start.id}
        queue: deque[tuple[str, int]] = deque([(start.id, 0)])
        while queue:
            current, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for edge, direction in self.neighbours(current):
                nxt = edge.target if direction == "->" else edge.source
                if nxt in seen:
                    continue
                seen.add(nxt)
                previous[nxt] = (current, edge, direction)
                if nxt == goal.id:
                    return self._rebuild(previous, start.id, goal.id)
                queue.append((nxt, depth + 1))
        return None

    def _rebuild(
        self, previous: dict[str, tuple[str, Edge, str]], start: str, goal: str
    ) -> list[Hop]:
        hops: list[Hop] = []
        cursor = goal
        while cursor != start:
            prev, edge, direction = previous[cursor]
            frm = self.nodes.get(prev)
            to = self.nodes.get(cursor)
            hops.append(
                Hop(
                    frm=frm.label if frm else prev,
                    to=to.label if to else cursor,
                    relation=edge.relation,
                    confidence=edge.confidence,
                    direction=direction,
                )
            )
            cursor = prev
        hops.reverse()
        return hops

    def query(
        self, question: str, *, limit: int = 12, expand: bool = True
    ) -> list[tuple[Node, float]]:
        """Score nodes against a plain-language question, returning a subgraph seed.

        Scoring is lexical and deterministic — exact token hit, then prefix, then
        substring — with a small degree bonus so a well-connected match outranks
        an obscure one. One hop of expansion is added so the answer carries the
        neighbourhood, which is what makes this cheaper than grepping.
        """
        tokens = [t for t in _tokens(question) if t not in _STOPWORDS]
        if not tokens:
            return []
        scores: dict[str, float] = {}
        for node in self.nodes.values():
            haystack = f"{node.label} {node.id} {node.file or ''}".lower()
            node_tokens = set(_tokens(haystack))
            score = 0.0
            for token in tokens:
                if token in node_tokens:
                    score += 3.0
                elif any(word.startswith(token) for word in node_tokens):
                    score += 1.5
                elif token in haystack:
                    score += 0.75
            if score:
                scores[node.id] = score + min(self.degree(node.id), 20) * 0.05
        if expand:
            for node_id, score in list(scores.items()):
                for edge, direction in self.neighbours(node_id):
                    other = edge.target if direction == "->" else edge.source
                    if other not in scores:
                        scores[other] = score * 0.25
        ranked = sorted(
            ((self.nodes[nid], sc) for nid, sc in scores.items() if nid in self.nodes),
            key=lambda pair: (-pair[1], pair[0].label),
        )
        return ranked[:limit]

    def stats(self) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        for node in self.nodes.values():
            kinds[node.kind] = kinds.get(node.kind, 0) + 1
        extracted = sum(1 for e in self.edges if e.confidence == EXTRACTED)
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "extracted_edges": extracted,
            "inferred_edges": len(self.edges) - extracted,
            "kinds": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
            "generator": self.generator,
            "source": str(self.source_path) if self.source_path else None,
        }
