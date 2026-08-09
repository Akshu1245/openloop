"""Dependency-free local graph extractor.

Rationale: making ``graphify`` a hard dependency of Universal Loop would trade
one honest failure ("no graph available") for a worse one — an install that
breaks on any machine where a tree-sitter wheel does not build. So the plane has
a floor: a regex extractor over source text that emits the *same* graph shape,
with the same provenance tags, using only the standard library.

It is deliberately narrower than a real AST pass and says so: every edge it
resolves across files is tagged ``INFERRED``, and only direct textual facts
(a file declaring a symbol, a file naming an import) are ``EXTRACTED``. The
purpose is a useful architectural map when graphify is absent, not parity with
it. ``loop graph status`` always reports which generator produced the graph so
a host is never misled about the precision it is reading.
"""

from __future__ import annotations

import re
from pathlib import Path

from uloop.graph.model import EXTRACTED, INFERRED, Edge, KnowledgeGraph, Node

#: Extensions we attempt. Anything else is counted as a file node only.
_LANG_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "ts",
    ".tsx": "ts",
    ".js": "ts",
    ".jsx": "ts",
    ".mjs": "ts",
    ".cjs": "ts",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
}

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".loop",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        "target",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "site-packages",
        "graphify-out",
        ".next",
        ".turbo",
        "coverage",
        "htmlcov",
    }
)

MAX_FILES = 4_000
MAX_FILE_BYTES = 512_000

_DECL_PATTERNS: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "python": [
        (re.compile(r"^\s*class\s+([A-Za-z_]\w*)"), "class"),
        (re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)"), "function"),
    ],
    "ts": [
        (re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$]\w*)"), "class"),
        (
            re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$]\w*)"),
            "function",
        ),
        (
            re.compile(
                r"^\s*(?:export\s+)?(?:const|let)\s+([A-Za-z_$]\w*)\s*[:=]\s*(?:async\s*)?\("
            ),
            "function",
        ),
        (re.compile(r"^\s*(?:export\s+)?(?:interface|type)\s+([A-Za-z_$]\w*)"), "type"),
    ],
    "go": [
        (re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"), "function"),
        (re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)"), "type"),
    ],
    "rust": [
        (re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"), "function"),
        (re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)"), "type"),
    ],
    "java": [
        (
            re.compile(
                r"^\s*(?:public|private|protected)?\s*(?:final\s+)?(?:class|interface|enum)\s+([A-Za-z_]\w*)"
            ),
            "class",
        ),
    ],
    "ruby": [
        (re.compile(r"^\s*class\s+([A-Z]\w*)"), "class"),
        (re.compile(r"^\s*def\s+([a-z_]\w*)"), "function"),
    ],
}
_DECL_PATTERNS["php"] = _DECL_PATTERNS["java"]
_DECL_PATTERNS["csharp"] = _DECL_PATTERNS["java"]
_DECL_PATTERNS["kotlin"] = _DECL_PATTERNS["rust"]
_DECL_PATTERNS["swift"] = _DECL_PATTERNS["rust"]

_PY_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))")
_JS_IMPORT = re.compile(r"""(?:from|require\()\s*['"]([^'"]+)['"]""")
_GO_IMPORT = re.compile(r"""^\s*(?:import\s+)?["']([\w./-]+)["']""")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_RATIONALE = re.compile(r"(?:#|//|--)\s*(NOTE|WHY|TODO|HACK|ADR|RFC)\s*:\s*(.+)")


def _iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if len(files) >= MAX_FILES:
            break
        if not path.is_file():
            continue
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if path.suffix not in _LANG_BY_SUFFIX:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        files.append(path)
    return files


def _module_candidates(spec: str, language: str) -> list[str]:
    """Turn an import specifier into plausible relative-path stems."""
    spec = spec.strip()
    if not spec:
        return []
    if language == "python":
        parts = [p for p in spec.split(".") if p]
        return ["/".join(parts)] if parts else []
    cleaned = spec.split("?")[0].rstrip("/")
    cleaned = re.sub(r"\.(?:js|ts|jsx|tsx|mjs|cjs)$", "", cleaned)
    cleaned = cleaned.lstrip("./")
    return [cleaned] if cleaned else []


def extract_local_graph(root: Path, *, max_files: int = MAX_FILES) -> KnowledgeGraph:
    """Build a graph of ``root`` from source text alone (no deps, no LLM)."""
    root = Path(root).resolve()
    graph = KnowledgeGraph(generator="uloop-local")
    files = _iter_files(root)[:max_files]

    # Pass 1: file nodes + declarations + rationale comments.
    stems: dict[str, str] = {}  # path stem without extension -> file node id
    for path in files:
        rel = path.relative_to(root).as_posix()
        language = _LANG_BY_SUFFIX[path.suffix]
        file_id = f"file:{rel}"
        graph.nodes[file_id] = Node(id=file_id, label=rel, kind="file", file=rel)
        stem = rel.rsplit(".", 1)[0]
        stems[stem] = file_id
        if stem.endswith("/index"):
            stems[stem[: -len("/index")]] = file_id

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        patterns = _DECL_PATTERNS.get(language, ())
        for lineno, line in enumerate(text.split("\n"), start=1):
            for pattern, kind in patterns:
                match = pattern.match(line)
                if not match:
                    continue
                name = match.group(1)
                node_id = f"{rel}::{name}"
                graph.nodes[node_id] = Node(
                    id=node_id, label=name, kind=kind, file=rel, line=lineno
                )
                # A file declaring a symbol is read directly off the source.
                graph.edges.append(Edge(file_id, node_id, "declares", EXTRACTED))
            note = _RATIONALE.search(line)
            if note:
                tag, body = note.group(1), note.group(2).strip()[:160]
                note_id = f"{rel}#{lineno}:{tag}"
                graph.nodes[note_id] = Node(
                    id=note_id, label=f"{tag}: {body}", kind="rationale", file=rel, line=lineno
                )
                graph.edges.append(Edge(file_id, note_id, "documents", EXTRACTED))

    # Pass 2: imports. The specifier itself is EXTRACTED; resolving it to a file
    # in this repo is a resolution step, hence INFERRED.
    for path in files:
        rel = path.relative_to(root).as_posix()
        language = _LANG_BY_SUFFIX[path.suffix]
        file_id = f"file:{rel}"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        specs: list[str] = []
        for line in text.split("\n"):
            if language == "python":
                match = _PY_IMPORT.match(line)
                if match:
                    specs.append(match.group(1) or match.group(2) or "")
            elif language == "ts":
                specs.extend(_JS_IMPORT.findall(line))
            elif language == "go":
                match = _GO_IMPORT.match(line)
                if match:
                    specs.append(match.group(1))
        for spec in dict.fromkeys(s for s in specs if s):
            resolved: str | None = None
            for candidate in _module_candidates(spec, language):
                if candidate in stems:
                    resolved = stems[candidate]
                    break
                suffix_hit = next((v for k, v in stems.items() if k.endswith(candidate)), None)
                if suffix_hit:
                    resolved = suffix_hit
                    break
            if resolved and resolved != file_id:
                graph.edges.append(Edge(file_id, resolved, "imports", INFERRED))
            else:
                ext_id = f"external:{spec}"
                if ext_id not in graph.nodes:
                    graph.nodes[ext_id] = Node(id=ext_id, label=spec, kind="external")
                graph.edges.append(Edge(file_id, ext_id, "depends_on", EXTRACTED))

    # Pass 3: symbol references. Without this, declarations sit at degree 1 and
    # the "what flows through what" question has no answer at all. Only globally
    # unique symbol names are used: a name declared in two places cannot be
    # resolved lexically, and guessing would manufacture false edges. Every edge
    # here is INFERRED, because a matching token is evidence of a reference, not
    # proof of one.
    unique: dict[str, str] = {}
    ambiguous: set[str] = set()
    for node in graph.nodes.values():
        if node.kind not in ("function", "class", "type"):
            continue
        if len(node.label) < 4:
            continue  # too short to be distinctive; would match noise
        if node.label in unique:
            ambiguous.add(node.label)
        else:
            unique[node.label] = node.id
    for name in ambiguous:
        unique.pop(name, None)

    for path in files:
        rel = path.relative_to(root).as_posix()
        file_id = f"file:{rel}"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        seen_here: set[str] = set()
        for token in set(_IDENT_RE.findall(text)):
            target = unique.get(token)
            if target is None or target in seen_here:
                continue
            if graph.nodes[target].file == rel:
                continue  # declared here; the declares edge already says this
            seen_here.add(target)
            graph.edges.append(Edge(file_id, target, "references", INFERRED))

    graph._reindex()
    return graph
