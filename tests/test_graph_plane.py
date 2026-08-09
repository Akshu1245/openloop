"""Knowledge Graph plane tests.

Covers the three claims the plane makes: it reads graphify's real on-disk shape,
it produces a usable graph with no dependencies at all, and the briefing reaches
every host through the prompt compiler while staying inside the token budget.
"""

from __future__ import annotations

import json
from pathlib import Path

from uloop.context.budget import TRIM_ORDER, enforce_prompt_budget, estimate_tokens
from uloop.graph import build_graph, discover_graph, load_graph, render_briefing
from uloop.graph.local import extract_local_graph
from uloop.graph.model import EXTRACTED, INFERRED, KnowledgeGraph
from uloop.graph.render import SECTION_TITLE
from uloop.graph.skill import render_graph_skill
from uloop.models import HostTask, Phase
from uloop.prompts.compiler import compile_prompt

# --- graphify compatibility -------------------------------------------------

# The NetworkX node-link shape graphify writes, including the legacy "links"
# key and the kind/type + file/source_file drift the loader must absorb.
GRAPHIFY_PAYLOAD = {
    "nodes": [
        {
            "id": "APIRouter",
            "label": "APIRouter",
            "type": "class",
            "source_file": "routing.py",
            "line": 2210,
            "community": 2,
        },
        {
            "id": "Dependant",
            "label": "Dependant",
            "kind": "class",
            "file": "dependencies/models.py",
            "lineno": 12,
        },
        {
            "id": "FastAPI",
            "label": "FastAPI",
            "type": "class",
            "source_file": "applications.py",
            "line": 48,
        },
    ],
    "links": [
        {
            "source": "APIRouter",
            "target": "Dependant",
            "relation": "uses",
            "confidence": "INFERRED",
        },
        {
            "source": "FastAPI",
            "target": "APIRouter",
            "relation": "includes",
            "confidence": "EXTRACTED",
        },
        {
            "source": "APIRouter",
            "target": "ModelField",
            "relation": "references",
            "confidence": "EXTRACTED",
        },
    ],
}


def test_reads_graphify_node_link_shape(tmp_path: Path) -> None:
    path = tmp_path / "graphify-out" / "graph.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(GRAPHIFY_PAYLOAD), encoding="utf-8")

    graph, source = load_graph(tmp_path)
    assert graph is not None and source is not None
    assert source.generator == "graphify"
    assert source.precision.startswith("AST")

    node = graph.resolve("APIRouter")
    assert node is not None
    assert node.kind == "class"
    assert node.location == "routing.py:2210"
    # "kind"/"file"/"lineno" spellings resolve identically.
    other = graph.resolve("Dependant")
    assert other is not None and other.location == "dependencies/models.py:12"
    # An edge endpoint the dump never declared is synthesised, not dropped.
    assert graph.resolve("ModelField") is not None
    assert len(graph.edges) == 3


def test_provenance_is_preserved_per_edge(tmp_path: Path) -> None:
    path = tmp_path / "graphify-out" / "graph.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(GRAPHIFY_PAYLOAD), encoding="utf-8")
    graph, _ = load_graph(tmp_path)
    assert graph is not None
    answer = graph.explain("APIRouter")
    assert answer is not None
    tags = {c["relation"]: c["confidence"] for c in answer["connections"]}
    assert tags["uses"] == INFERRED
    assert tags["includes"] == EXTRACTED


def test_path_query_is_undirected_but_keeps_direction(tmp_path: Path) -> None:
    graph = KnowledgeGraph.from_payload(GRAPHIFY_PAYLOAD)
    hops = graph.path("Dependant", "FastAPI")
    assert hops is not None and len(hops) == 2
    rendered = " | ".join(h.render() for h in hops)
    assert "<--uses--" in rendered  # traversed backwards, and says so
    assert graph.path("FastAPI", "NoSuchThing") is None


def test_unknown_endpoints_and_corrupt_graph_do_not_raise(tmp_path: Path) -> None:
    bad = tmp_path / "graphify-out" / "graph.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{not json", encoding="utf-8")
    graph, source = load_graph(tmp_path)
    assert graph is None  # degrades to "no graph", never an exception
    assert source is not None


# --- dependency-free local extraction --------------------------------------


def _sample_project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "core.py").write_text(
        "# WHY: the budget is the only brake on context cost\n"
        "class Budget:\n"
        "    def check(self):\n"
        "        return True\n",
        encoding="utf-8",
    )
    (root / "pkg" / "engine.py").write_text(
        "from pkg.core import Budget\nimport json\n\n\ndef run():\n    return Budget()\n",
        encoding="utf-8",
    )
    (root / "web.ts").write_text(
        'import { run } from "./pkg/engine";\nexport class Panel {}\n', encoding="utf-8"
    )
    (root / "node_modules").mkdir()
    (root / "node_modules" / "junk.py").write_text("class Junk: pass\n", encoding="utf-8")


def test_local_extractor_needs_no_dependencies(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)

    assert graph.generator == "uloop-local"
    assert graph.resolve("Budget") is not None
    assert graph.resolve("run") is not None
    # Vendored trees are excluded, so the map describes the project.
    assert graph.resolve("Junk") is None

    # A declaration is read directly; resolving an import to a file is inferred.
    declares = [e for e in graph.edges if e.relation == "declares"]
    imports = [e for e in graph.edges if e.relation == "imports"]
    assert declares and all(e.confidence == EXTRACTED for e in declares)
    assert imports and all(e.confidence == INFERRED for e in imports)
    # Third-party specifiers stay as honest external nodes.
    assert any(e.relation == "depends_on" for e in graph.edges)
    # Rationale comments become first-class nodes.
    assert any(n.kind == "rationale" for n in graph.nodes.values())


def test_cross_language_import_resolution(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)
    hops = graph.path("web.ts", "pkg/core.py")
    assert hops is not None and hops  # TS -> engine.py -> core.py


def test_build_falls_back_to_local_and_caches(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph, source = build_graph(tmp_path, prefer_graphify=False)
    assert source.generator == "uloop-local"
    assert source.path == tmp_path / ".loop" / "graph" / "graph.json"
    assert source.path.is_file()
    assert not graph.is_empty

    # The cache is discoverable on the next run, and round-trips losslessly.
    found = discover_graph(tmp_path)
    assert found is not None and found.path == source.path
    reloaded, _ = load_graph(tmp_path)
    assert reloaded is not None
    assert len(reloaded.nodes) == len(graph.nodes)
    assert len(reloaded.edges) == len(graph.edges)


def test_graphify_output_wins_over_local_cache(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    build_graph(tmp_path, prefer_graphify=False)
    gpath = tmp_path / "graphify-out" / "graph.json"
    gpath.parent.mkdir(parents=True)
    gpath.write_text(json.dumps(GRAPHIFY_PAYLOAD), encoding="utf-8")
    source = discover_graph(tmp_path)
    assert source is not None and source.generator == "graphify"


def test_explicit_path_and_env_override(tmp_path: Path, monkeypatch) -> None:
    explicit = tmp_path / "custom.json"
    explicit.write_text(json.dumps(GRAPHIFY_PAYLOAD), encoding="utf-8")
    assert discover_graph(tmp_path, explicit=explicit) is not None
    monkeypatch.setenv("ULOOP_GRAPH_JSON", str(explicit))
    found = discover_graph(tmp_path)
    assert found is not None and found.path == explicit


# --- host-agnostic delivery -------------------------------------------------


def test_briefing_is_scoped_and_bounded(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)
    briefing = render_briefing(graph, focus="tighten the Budget check", max_tokens=1_000)

    assert SECTION_TITLE in briefing.section
    assert "Budget" in briefing.section
    assert briefing.tokens <= 1_000
    assert "loop graph query" in briefing.section
    # The host is told which relations are only inferred.
    assert "inferred" in briefing.section.lower()


def test_briefing_respects_a_tiny_cap(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)
    briefing = render_briefing(graph, focus="engine", max_tokens=160)
    assert briefing.tokens <= 260  # header + marker floor
    assert briefing.truncated


def test_empty_graph_renders_nothing(tmp_path: Path) -> None:
    briefing = render_briefing(KnowledgeGraph())
    assert briefing.section == ""
    assert briefing.tokens == 0


def _task(**kwargs) -> HostTask:
    base: dict = {
        "run_id": "run-1",
        "phase": Phase.BOUNDED_EXECUTION,
        "goal_summary": "Bound the budget",
        "bounded_task": "Adjust Budget.check",
        "success_criteria": ["tests pass"],
    }
    base.update(kwargs)
    return HostTask(**base)


def test_every_host_gets_the_graph_through_the_compiler(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)
    briefing = render_briefing(graph, focus="Budget")

    with_graph = compile_prompt(_task(graph_block=briefing.section, graph_source="uloop-local"))
    without = compile_prompt(_task())

    assert SECTION_TITLE in with_graph
    assert SECTION_TITLE not in without
    # Correctness-bearing sections survive the injection.
    for required in (
        "## Bounded task (do only this)",
        "## Exact success criteria",
        "## Stop condition",
    ):
        assert required in with_graph


def test_graph_section_is_sacrificed_first_under_pressure(tmp_path: Path) -> None:
    _sample_project(tmp_path)
    graph = extract_local_graph(tmp_path)
    briefing = render_briefing(graph, focus="Budget")
    prompt = compile_prompt(_task(graph_block=briefing.section))

    # The graph is supplemental, so it must be the first thing the budget drops.
    assert TRIM_ORDER[0] == SECTION_TITLE
    squeezed, report = enforce_prompt_budget(prompt, 1_200)
    assert estimate_tokens(squeezed) <= 1_200
    assert "## Bounded task (do only this)" in squeezed
    assert report.trims and report.trims[0].section == SECTION_TITLE


def test_single_skill_replaces_per_assistant_variants() -> None:
    body = render_graph_skill()
    assert "loop graph query" in body
    assert "INFERRED" in body
    # Host-neutral: no assistant is named anywhere in the skill.
    lowered = body.lower()
    for host in ("claude", "codex", "gemini", "cursor", "copilot", "aider"):
        assert host not in lowered
