"""Self-improvement — small, evidence-backed edits to durable context.

This is the part that is easy to get dangerously wrong. An agent that rewrites
its own instructions from its own claims launders a hallucination into
permanent project truth. So the rules here are deliberately narrow:

1. **Evidence gate.** A proposal is only generated from a run the deterministic
   verification plane marked verified. An unverified or self-reported success
   produces zero proposals.
2. **Small edits.** One append-only bullet per proposal, capped at
   :data:`MAX_EDIT_CHARS`, at most :data:`MAX_EDITS_PER_RUN` per run. No
   rewrites, no deletions, no reordering.
3. **Provenance.** Every applied edit is appended to ``JOURNAL.jsonl`` with the
   run id and the evidence string, so any line in a context file can be traced
   back to the run that earned it — and reverted.
4. **Human gate by default.** Edits auto-apply only at autonomy L3, or when the
   operator passes ``--yes``.

No model call happens here. Proposals are derived deterministically from run
records, which is why the same run always yields the same proposal.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from uloop.context.files import (
    context_dir,
    load_context_files,
    render_context_file,
    screen_for_injection,
    write_context_file,
)

MAX_EDIT_CHARS = 400
MAX_EDITS_PER_RUN = 3
JOURNAL_NAME = "JOURNAL.jsonl"
#: Confidence granted to a brand-new lesson, and the bump applied when a later
#: run corroborates one that already exists.
NEW_CONFIDENCE = 0.55
CORROBORATION_BUMP = 0.1


@dataclass
class ContextEdit:
    """A proposed append to one context file."""

    target: str
    kind: str
    line: str
    evidence: str
    rationale: str
    run_id: str | None = None
    scope: list[str] = field(default_factory=list)
    mode: str = "append"  # append | create | corroborate

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def propose_edits(
    root: Path,
    *,
    run: Any = None,
    verified: bool | None = None,
    max_edits: int = MAX_EDITS_PER_RUN,
) -> list[ContextEdit]:
    """Derive context edits from a finished run.

    ``run`` is a :class:`uloop.models.RunRecord` (or any object exposing
    ``run_id``, ``goal``, ``status``, ``metadata`` and ``warnings``). Returns an
    empty list when the run is not verified — that is the point.
    """
    if run is None:
        return []

    metadata = dict(getattr(run, "metadata", {}) or {})
    run_id = str(getattr(run, "run_id", "") or "unknown")
    is_verified = verified if verified is not None else _is_verified(run, metadata)
    if not is_verified:
        return []

    existing = {c.name: c for c in load_context_files(root)}
    proposals: list[ContextEdit] = []

    # 1. A repair that actually worked is the highest-value lesson in the loop:
    #    it encodes a failure mode this repository really has.
    repairs = metadata.get("repair_history") or metadata.get("repairs") or []
    for repair in _as_list(repairs)[:2]:
        summary = _one_line(repair)
        if not summary:
            continue
        proposals.append(
            ContextEdit(
                target="repair-lessons",
                kind="instruction",
                line=f"Verified repair: {summary}",
                evidence=f"run:{run_id} verified after repair",
                rationale="A repair that passed deterministic verification is a real failure mode of this repo.",
                run_id=run_id,
                scope=[],
            )
        )

    # 2. The command set that produced a verified run — the single fact new
    #    contributors and fresh sessions get wrong most often.
    commands = metadata.get("verified_commands") or metadata.get("permitted_commands") or []
    cmds = [_one_line(c) for c in _as_list(commands) if _one_line(c)][:4]
    if cmds:
        proposals.append(
            ContextEdit(
                target="verified-commands",
                kind="fact",
                line="Commands verified in this repo: " + ", ".join(f"`{c}`" for c in cmds),
                evidence=f"run:{run_id} verification passed",
                rationale="Records the invocation that is known to work, so later runs stop guessing.",
                run_id=run_id,
                scope=[],
            )
        )

    # 3. Recurring soft failures. One warning is noise; a warning that shows up
    #    in a verified run is a real rough edge worth writing down.
    warnings = [_one_line(w) for w in _as_list(getattr(run, "warnings", []) or []) if _one_line(w)]
    for warning in warnings[:2]:
        proposals.append(
            ContextEdit(
                target="known-rough-edges",
                kind="note",
                line=f"Expect: {warning}",
                evidence=f"run:{run_id} warning during a verified run",
                rationale="Pre-warns the next run about a soft failure that does not block verification.",
                run_id=run_id,
                scope=[],
            )
        )

    # Normalise, screen, de-duplicate against what is already written down.
    out: list[ContextEdit] = []
    for edit in proposals:
        edit.line = edit.line[:MAX_EDIT_CHARS].strip()
        if not edit.line or screen_for_injection(edit.line):
            continue
        current = existing.get(edit.target)
        if current is None:
            edit.mode = "create"
        elif _already_recorded(current.body, edit.line):
            edit.mode = "corroborate"
        if any(o.target == edit.target and o.line == edit.line for o in out):
            continue
        out.append(edit)
        if len(out) >= max(0, max_edits):
            break
    return out


def apply_edits(root: Path, edits: list[ContextEdit]) -> list[dict[str, Any]]:
    """Apply proposals and journal them. Returns one record per applied edit."""
    applied: list[dict[str, Any]] = []
    for edit in edits:
        if not edit.line or screen_for_injection(edit.line):
            continue
        line = edit.line[:MAX_EDIT_CHARS].strip()
        existing = {c.name: c for c in load_context_files(root)}
        current = existing.get(edit.target)

        if current is None:
            item = write_context_file(
                root,
                edit.target,
                f"- {line}",
                kind=edit.kind,
                scope=edit.scope,
                confidence=NEW_CONFIDENCE,
                evidence=[edit.evidence],
            )
            action = "created"
        elif _already_recorded(current.body, line):
            # Corroboration raises confidence instead of duplicating the line.
            current.confidence = min(1.0, current.confidence + CORROBORATION_BUMP)
            if edit.evidence not in current.evidence:
                current.evidence = (current.evidence + [edit.evidence])[-12:]
            current.updated_at = _now()
            current.path.write_text(render_context_file(current), encoding="utf-8")
            item = current
            action = "corroborated"
        else:
            body = current.body.rstrip() + f"\n- {line}"
            if edit.evidence not in current.evidence:
                current.evidence = (current.evidence + [edit.evidence])[-12:]
            item = write_context_file(
                root,
                current.name,
                body,
                kind=current.kind,
                scope=current.scope,
                confidence=min(1.0, current.confidence + 0.05),
                evidence=current.evidence,
            )
            action = "appended"

        record = {
            "at": _now(),
            "action": action,
            "target": item.name,
            "line": line,
            "evidence": edit.evidence,
            "rationale": edit.rationale,
            "run_id": edit.run_id,
            "confidence": round(item.confidence, 3),
        }
        _journal(root, record)
        applied.append(record)
    return applied


def read_journal(root: Path, *, limit: int = 50) -> list[dict[str, Any]]:
    """Return the most recent journal entries, newest last."""
    path = context_dir(root) / JOURNAL_NAME
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return rows[-max(1, limit) :]


def revert_last(root: Path) -> dict[str, Any] | None:
    """Remove the line added by the most recent ``appended``/``created`` entry."""
    entries = read_journal(root, limit=10_000)
    for record in reversed(entries):
        if record.get("action") not in {"appended", "created"}:
            continue
        target = str(record.get("target") or "")
        line = str(record.get("line") or "")
        files = {c.name: c for c in load_context_files(root)}
        item = files.get(target)
        if item is None:
            continue
        kept = [ln for ln in item.body.splitlines() if ln.strip() != f"- {line}"]
        new_body = "\n".join(kept).strip()
        if new_body:
            write_context_file(
                root,
                item.name,
                new_body,
                kind=item.kind,
                scope=item.scope,
                confidence=item.confidence,
                evidence=item.evidence,
            )
        else:
            item.path.unlink(missing_ok=True)
        _journal(root, {"at": _now(), "action": "reverted", "target": target, "line": line})
        return record
    return None


# ------------------------------------------------------------------- internals


def _journal(root: Path, record: dict[str, Any]) -> None:
    directory = context_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / JOURNAL_NAME).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")


def _is_verified(run: Any, metadata: dict[str, Any]) -> bool:
    """Only the deterministic verification plane can mark a run verified."""
    status = getattr(getattr(run, "status", None), "value", getattr(run, "status", ""))
    if str(status) not in {"completed", "completed_with_warnings"}:
        return False
    verification = metadata.get("verification") or {}
    if isinstance(verification, dict):
        if verification.get("passed") is True or verification.get("ok") is True:
            return True
        if verification.get("passed") is False or verification.get("ok") is False:
            return False
    evidence = metadata.get("evidence") or {}
    if isinstance(evidence, dict) and evidence.get("verified") is True:
        return True
    # A completed run with no verification record is not evidence.
    return bool(metadata.get("verified") is True)


def _already_recorded(body: str, line: str) -> bool:
    needle = _normalise(line)
    return any(_normalise(existing) == needle for existing in body.splitlines())


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip().lstrip("- ")


def _one_line(value: Any) -> str:
    if isinstance(value, dict):
        value = (
            value.get("summary") or value.get("detail") or value.get("message") or json.dumps(value)
        )
    text = " ".join(str(value).split())
    return text[:MAX_EDIT_CHARS].strip()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _now() -> str:
    return datetime.now(UTC).isoformat()
