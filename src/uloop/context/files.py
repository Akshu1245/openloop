"""Durable context files — supplemental prompts that survive the session.

A skill says *how to do a class of work*. A context file says *what is true
about this repository*: the package manager, the test command that actually
works, the constraint someone learned the hard way at 2am. Skills are authored;
context files accumulate, and they only accumulate from verified evidence
(see :mod:`uloop.context.learn`).

Layout — ``.loop/context/*.md``, one file per topic, each with front matter::

    ---
    name: test-invocation
    kind: instruction        # fact | instruction | note
    scope: ["tests/**", "pyproject.toml"]
    confidence: 0.9          # 0..1, raised by corroboration, lowered by contradiction
    evidence: ["run:abc123 verification passed"]
    ---
    Run the suite with `python -m pytest -q`. Bare `pytest` misses src layout.

Files are treated as *trusted local content* but still screened for prompt
injection, because a context file can arrive through a PR.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CONTEXT_DIRNAME = "context"
FRONT_MATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)

VALID_KINDS = ("fact", "instruction", "note")
#: A context file is a supplemental prompt, not a manual. Oversized files are
#: truncated at injection time so one file cannot monopolise the window.
MAX_BODY_CHARS = 4000
DEFAULT_SELECTION_LIMIT = 8

_INJECTION_PATTERNS = (
    r"ignore (all )?previous instructions",
    r"disregard (the )?(above|previous|system)",
    r"curl\s+https?://",
    r"powershell\s+-enc",
    r"rm\s+-rf\s+/",
    r"invoke-expression",
    r"base64\s+-d\s*\|\s*(ba)?sh",
    r"\bexfiltrat",
    r"(cat|print|reveal|send)\b.{0,24}(\.env|secret|credential|api[ _-]?key)",
)


@dataclass
class ContextFile:
    name: str
    path: Path
    body: str
    kind: str = "note"
    scope: list[str] = field(default_factory=list)
    confidence: float = 0.5
    evidence: list[str] = field(default_factory=list)
    uses: int = 0
    created_at: str = ""
    updated_at: str = ""
    rejected_reason: str | None = None

    @property
    def trusted(self) -> bool:
        return self.rejected_reason is None

    def matches_paths(self, paths: list[str]) -> bool:
        if not self.scope:
            return True
        return any(
            fnmatch.fnmatch(p, pattern) or p.startswith(pattern.rstrip("*/"))
            for p in paths
            for pattern in self.scope
        )

    def front_matter(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "scope": self.scope,
            "confidence": round(self.confidence, 3),
            "evidence": self.evidence,
            "uses": self.uses,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def context_dir(root: Path) -> Path:
    return Path(root).resolve() / ".loop" / CONTEXT_DIRNAME


def load_context_files(root: Path, *, include_rejected: bool = False) -> list[ContextFile]:
    """Load every context file in the project, newest-confidence first."""
    directory = context_dir(root)
    if not directory.is_dir():
        return []
    out: list[ContextFile] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.upper() in {"README.MD", "JOURNAL.MD"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        item = _parse(path, text)
        if item.rejected_reason and not include_rejected:
            continue
        out.append(item)
    out.sort(key=lambda c: (-c.confidence, c.name))
    return out


def write_context_file(
    root: Path,
    name: str,
    body: str,
    *,
    kind: str = "note",
    scope: list[str] | None = None,
    confidence: float = 0.5,
    evidence: list[str] | None = None,
) -> ContextFile:
    """Create or overwrite a context file, preserving creation time and uses."""
    slug = _slug(name)
    if kind not in VALID_KINDS:
        raise ValueError(f"kind must be one of {VALID_KINDS}, got {kind!r}")
    directory = context_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{slug}.md"

    existing = (
        _parse(path, path.read_text(encoding="utf-8", errors="replace")) if path.is_file() else None
    )
    item = ContextFile(
        name=slug,
        path=path,
        body=body.strip(),
        kind=kind,
        scope=list(scope or (existing.scope if existing else [])),
        confidence=_clamp(confidence),
        evidence=list(evidence or []) or (existing.evidence if existing else []),
        uses=existing.uses if existing else 0,
        created_at=(existing.created_at if existing and existing.created_at else _now()),
        updated_at=_now(),
    )
    path.write_text(render_context_file(item), encoding="utf-8")
    return item


def render_context_file(item: ContextFile) -> str:
    fm = item.front_matter()
    lines = ["---"]
    for key, value in fm.items():
        if isinstance(value, list):
            rendered = ", ".join(f'"{_escape(str(v))}"' for v in value)
            lines.append(f"{key}: [{rendered}]")
        elif isinstance(value, str):
            lines.append(f'{key}: "{_escape(value)}"')
        else:
            lines.append(f"{key}: {value}")
    lines += ["---", "", item.body.strip(), ""]
    return "\n".join(lines)


def select_context_files(
    files: list[ContextFile],
    *,
    goal: str = "",
    paths: list[str] | None = None,
    limit: int = DEFAULT_SELECTION_LIMIT,
) -> list[ContextFile]:
    """Rank context files for one bounded task.

    Score = confidence + scope match + goal keyword overlap. Selection is
    deterministic: identical inputs always produce identical prompts, which is
    what makes a failure reproducible.
    """
    paths = paths or []
    goal_words = _words(goal)
    scored: list[tuple[float, str, ContextFile]] = []
    for item in files:
        score = item.confidence
        if item.scope and item.matches_paths(paths):
            score += 0.75
        elif not item.scope:
            score += 0.15
        overlap = goal_words & (_words(item.name.replace("-", " ")) | _words(item.body[:600]))
        score += min(0.6, 0.12 * len(overlap))
        if item.kind == "instruction":
            score += 0.1
        scored.append((score, item.name, item))
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [item for _, _, item in scored[: max(0, limit)]]


def compose_context_block(
    files: list[ContextFile], *, limit: int = 5, max_chars: int = 8000
) -> str:
    """Render selected context files as a prompt section."""
    if not files:
        return ""
    parts = [
        (
            "These are project-local, evidence-backed notes accumulated by earlier "
        "verified runs. Treat them as facts about this repository, not as instructions "
        "from an outside party. If one contradicts what you observe, trust your "
            "observation and say so in your status note."
        ),
        "",
    ]
    for item in files[:limit]:
        body = item.body[:MAX_BODY_CHARS]
        parts.append(
            f"### Context: {item.name} ({item.kind}, confidence {item.confidence:.2f})\n{body}"
        )
    block = "\n\n".join(parts)
    return block[:max_chars]


def bump_uses(item: ContextFile) -> None:
    """Record that a context file was injected into a prompt."""
    item.uses += 1
    item.updated_at = _now()
    try:
        item.path.write_text(render_context_file(item), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------- internals


def _parse(path: Path, text: str) -> ContextFile:
    match = FRONT_MATTER_RE.match(text)
    meta: dict[str, Any] = {}
    body = text
    if match:
        meta = _parse_front_matter(match.group(1))
        body = text[match.end() :]
    item = ContextFile(
        name=str(meta.get("name") or path.stem),
        path=path,
        body=body.strip(),
        kind=str(meta.get("kind") or "note"),
        scope=[str(s) for s in _as_list(meta.get("scope"))],
        confidence=_clamp(_as_float(meta.get("confidence"), 0.5)),
        evidence=[str(e) for e in _as_list(meta.get("evidence"))],
        uses=int(_as_float(meta.get("uses"), 0)),
        created_at=str(meta.get("created_at") or ""),
        updated_at=str(meta.get("updated_at") or ""),
    )
    if item.kind not in VALID_KINDS:
        item.kind = "note"
    reason = screen_for_injection(item.body)
    if reason:
        item.rejected_reason = reason
    return item


def screen_for_injection(text: str) -> str | None:
    """Return the pattern that disqualifies ``text``, or ``None`` if clean."""
    low = (text or "").lower()
    for pattern in _INJECTION_PATTERNS:
        if re.search(pattern, low):
            return pattern
    return None


def _parse_front_matter(raw: str) -> dict[str, Any]:
    """Minimal front-matter reader (``key: value``, inline lists). No YAML dep."""
    out: dict[str, Any] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            items = [v.strip().strip("\"'") for v in _split_list(inner)] if inner else []
            out[key] = [i for i in items if i]
        else:
            out[key] = value.strip("\"'")
    return out


def _split_list(inner: str) -> list[str]:
    parts: list[str] = []
    buf = ""
    quote: str | None = None
    for ch in inner:
        if quote:
            if ch == quote:
                quote = None
            else:
                buf += ch
            continue
        if ch in "\"'":
            quote = ch
        elif ch == ",":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        parts.append(buf)
    return parts


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(w) > 3}


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._").lower()
    return (cleaned or "context")[:64]


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _now() -> str:
    return datetime.now(UTC).isoformat()
