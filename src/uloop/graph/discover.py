"""Locating, building and caching the project graph.

Order of preference, most precise first:

1. an explicit path (``ULOOP_GRAPH_JSON`` or ``--graph``),
2. a graphify build in the project (``graphify-out/graph.json``),
3. a cached OpenLoop-local build (``.loop/graph/graph.json``),
4. a fresh local extraction.

``build_graph`` prefers to shell out to the real ``graphify`` CLI when it is on
PATH, because a tree-sitter AST graph is strictly better than a regex one. If it
is absent, or fails, or the environment forbids subprocesses, the local
extractor runs instead. The plane therefore always produces *something* and
always reports honestly which generator produced it — a graph that silently
degrades in precision would be exactly the kind of honesty gap the loop exists
to prevent.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from uloop.graph.local import extract_local_graph
from uloop.graph.model import KnowledgeGraph

ENV_GRAPH_PATH = "ULOOP_GRAPH_JSON"

GRAPHIFY_OUT = Path("graphify-out") / "graph.json"
LOCAL_CACHE = Path(".loop") / "graph" / "graph.json"

#: Generous but bounded: a large repo's AST pass is minutes, not hours, and an
#: unbounded build inside a governed loop would defeat the wall-clock budget.
BUILD_TIMEOUT_SECONDS = 900


@dataclass
class GraphSource:
    """Where a graph came from, and how much to trust its precision."""

    path: Path
    generator: str
    kind: str  # "graphify" | "uloop-local" | "explicit"

    @property
    def precision(self) -> str:
        return "AST (tree-sitter)" if self.generator.startswith("graphify") else "lexical (regex)"

    def to_dict(self) -> dict[str, str]:
        return {
            "path": str(self.path),
            "generator": self.generator,
            "kind": self.kind,
            "precision": self.precision,
        }


def _candidates(root: Path, explicit: Path | None) -> list[GraphSource]:
    out: list[GraphSource] = []
    if explicit:
        out.append(GraphSource(Path(explicit), "explicit", "explicit"))
    env_path = os.environ.get(ENV_GRAPH_PATH)
    if env_path:
        out.append(GraphSource(Path(env_path), "explicit", "explicit"))
    out.append(GraphSource(root / GRAPHIFY_OUT, "graphify", "graphify"))
    out.append(GraphSource(root / LOCAL_CACHE, "uloop-local", "uloop-local"))
    return out


def discover_graph(root: Path, *, explicit: Path | None = None) -> GraphSource | None:
    """First existing graph document, most precise first. No side effects."""
    for candidate in _candidates(Path(root), explicit):
        if candidate.path.is_file():
            return candidate
    return None


def load_graph(
    root: Path, *, explicit: Path | None = None
) -> tuple[KnowledgeGraph | None, GraphSource | None]:
    """Load the best available graph without building one."""
    source = discover_graph(root, explicit=explicit)
    if source is None:
        return None, None
    try:
        graph = KnowledgeGraph.from_file(source.path)
    except (OSError, ValueError, json.JSONDecodeError):
        # A corrupt graph is treated as no graph: the loop must not fail because
        # a supplemental context source is malformed.
        return None, source
    if graph.generator in ("unknown", ""):
        graph.generator = source.generator
    return graph, source


def graphify_available() -> bool:
    return shutil.which("graphify") is not None


def _run_graphify(root: Path) -> Path | None:
    """Try the real graphify CLI. Returns the graph path on success."""
    try:
        result = subprocess.run(
            ["graphify", "build", str(root)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    target = root / GRAPHIFY_OUT
    if result.returncode == 0 and target.is_file():
        return target
    return None


def build_graph(
    root: Path,
    *,
    prefer_graphify: bool = True,
    max_files: int | None = None,
) -> tuple[KnowledgeGraph, GraphSource]:
    """Produce a graph for ``root``, writing it where the loop can find it again."""
    root = Path(root).resolve()
    if prefer_graphify and graphify_available():
        built = _run_graphify(root)
        if built is not None:
            graph = KnowledgeGraph.from_file(built)
            graph.generator = "graphify"
            return graph, GraphSource(built, "graphify", "graphify")

    kwargs = {"max_files": max_files} if max_files else {}
    graph = extract_local_graph(root, **kwargs)
    target = root / LOCAL_CACHE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(graph.to_payload(), indent=2), encoding="utf-8")
    graph.source_path = target
    return graph, GraphSource(target, "uloop-local", "uloop-local")
