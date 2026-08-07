"""Declaration ledger — parses the host's assumption/ambiguity block.

Karpathy's first complaint is that models "make wrong assumptions on your behalf
and just run along with them without checking". A prompt asking nicely is not a
control. The control is: the host must emit declarations, the loop parses them,
unresolved ambiguity gates autonomy, and every declaration is journalled so an
operator can audit what the agent silently believed.

Pure text parsing. No model call, so the same session note always yields the
same ledger.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from uloop.discipline.charter import DECLARATION_TAGS

_MAX_ENTRY_CHARS = 400
_MAX_ENTRIES_PER_TAG = 25
_TAG_RE = re.compile(
    r"^\s*[-*>\s]*(" + "|".join(DECLARATION_TAGS) + r")\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE,
)
_NONE_RE = re.compile(r"^(none|n/?a|nothing|no assumptions?)\.?$", re.IGNORECASE)


@dataclass
class Declarations:
    assumptions: list[str] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)
    tradeoffs: list[str] = field(default_factory=list)
    pushbacks: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    explicit_none: bool = False

    @property
    def total(self) -> int:
        return len(self.assumptions) + len(self.ambiguities) + len(self.tradeoffs) + len(self.pushbacks)

    @property
    def declared(self) -> bool:
        """True when the host actually managed its confusion one way or another."""
        return self.total > 0 or self.explicit_none

    @property
    def unresolved(self) -> list[str]:
        """Ambiguities that block unattended (L3) continuation."""
        return list(self.ambiguities)

    def to_dict(self) -> dict[str, object]:
        return {
            "assumptions": self.assumptions,
            "ambiguities": self.ambiguities,
            "tradeoffs": self.tradeoffs,
            "pushbacks": self.pushbacks,
            "out_of_scope": self.out_of_scope,
            "explicit_none": self.explicit_none,
            "declared": self.declared,
        }


_BUCKETS = {
    "ASSUMPTION": "assumptions",
    "AMBIGUITY": "ambiguities",
    "TRADEOFF": "tradeoffs",
    "PUSHBACK": "pushbacks",
    "OUT_OF_SCOPE": "out_of_scope",
}


def parse_declarations(text: str | None) -> Declarations:
    """Extract tagged declarations from a free-form host session note."""
    result = Declarations()
    if not text:
        return result
    for line in text.splitlines()[:4000]:
        match = _TAG_RE.match(line)
        if not match:
            continue
        tag = match.group(1).upper()
        body = match.group(2).strip().strip("`").strip()
        if not body:
            continue
        bucket = _BUCKETS[tag]
        if _NONE_RE.match(body):
            if tag == "ASSUMPTION":
                result.explicit_none = True
            continue
        entries: list[str] = getattr(result, bucket)
        if len(entries) >= _MAX_ENTRIES_PER_TAG:
            continue
        entry = body[:_MAX_ENTRY_CHARS]
        if entry not in entries:
            entries.append(entry)
    return result


def read_session_declarations(paths: list[Path]) -> Declarations:
    """Parse the first readable candidate path (stdout log, session note, …)."""
    merged = Declarations()
    for path in paths:
        try:
            if not path.exists() or path.stat().st_size > 4_000_000:
                continue
            parsed = parse_declarations(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        for bucket in _BUCKETS.values():
            target: list[str] = getattr(merged, bucket)
            for entry in getattr(parsed, bucket):
                if entry not in target and len(target) < _MAX_ENTRIES_PER_TAG:
                    target.append(entry)
        merged.explicit_none = merged.explicit_none or parsed.explicit_none
    return merged


def journal_declarations(project_root: Path, run_id: str, declarations: Declarations) -> Path:
    """Append the ledger to `.loop/discipline/DECLARATIONS.jsonl` for audit."""
    directory = project_root / ".loop" / "discipline"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "DECLARATIONS.jsonl"
    record = {
        "ts": datetime.now(UTC).isoformat(),
        "run_id": run_id,
        **declarations.to_dict(),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def read_journal(project_root: Path, limit: int = 50) -> list[dict[str, object]]:
    path = project_root / ".loop" / "discipline" / "DECLARATIONS.jsonl"
    if not path.exists():
        return []
    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows[-limit:]
