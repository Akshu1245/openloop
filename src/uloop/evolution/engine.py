"""Controlled self-improvement for OpenLoop.

The invariant is intentionally boring: agents may *propose* changes, but only
verified history can seed automatic proposals and only benchmark-improving,
security-clean candidates may become active.  Promotion is explicit and every
activation carries enough state for a drift-safe rollback.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

from uloop.context.learn import ContextEdit, apply_edits, propose_edits
from uloop.evolution.models import (
    CandidateKind,
    CandidateState,
    EvaluationRecord,
    EvolutionCandidate,
    now_iso,
)


class EvolutionError(RuntimeError):
    pass


class EvolutionEngine:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.directory = self.root / ".loop" / "evolution"
        self.candidates_dir = self.directory / "candidates"
        self.candidates_dir.mkdir(parents=True, exist_ok=True)

    def list(self) -> list[EvolutionCandidate]:
        out: list[EvolutionCandidate] = []
        for path in sorted(self.candidates_dir.glob("evo_*.json")):
            try:
                out.append(EvolutionCandidate.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):  # corrupted candidates are never promotion-eligible
                continue
        return sorted(out, key=lambda item: item.created_at, reverse=True)

    def get(self, candidate_id: str) -> EvolutionCandidate:
        if not re.fullmatch(r"evo_[a-f0-9]{12}", candidate_id):
            raise EvolutionError("invalid candidate id")
        path = self.candidates_dir / f"{candidate_id}.json"
        if not path.is_file():
            raise EvolutionError(f"unknown candidate: {candidate_id}")
        return EvolutionCandidate.model_validate_json(path.read_text(encoding="utf-8"))

    def propose_from_run(
        self, run: Any, *, verified: bool | None = None
    ) -> list[EvolutionCandidate]:
        if not (_verified(run) if verified is None else verified):
            return []
        proposals: list[EvolutionCandidate] = []
        for edit in propose_edits(self.root, run=run, verified=verified):
            proposals.append(
                self._stage(
                    kind=CandidateKind.CONTEXT,
                    target=edit.target,
                    title=f"Learn context: {edit.target}",
                    rationale=edit.rationale,
                    source_run_id=str(run.run_id),
                    payload={
                        "kind": edit.kind,
                        "line": edit.line,
                        "evidence": edit.evidence,
                        "scope": edit.scope,
                    },
                )
            )

        commands = _clean_list((getattr(run, "metadata", {}) or {}).get("verified_commands"))
        if commands:
            goal = " ".join(str(getattr(run, "goal", "verified workflow")).split())[:240]
            name = "learned-" + _slug(goal)[:48].strip("-")
            front = {
                "name": name,
                "description": f"Verified project procedure learned from {run.run_id}.",
                "version": "0.1.0",
                "author": "OpenLoop evolution plane",
                "tags": ["learned", "project", "verified"],
                "triggers": _keywords(goal)[:8],
                "allowed_tools": ["shell", "filesystem"],
                "metadata": {"source_run": str(run.run_id), "generated": True},
            }
            body = [
                "---",
                yaml.safe_dump(front, sort_keys=False).strip(),
                "---",
                f"# {name}",
                "",
                "Use this procedure only when the current task matches the learned workflow.",
                "Re-check repository state before acting; historical evidence may become stale.",
                "",
                "## Verified procedure",
            ]
            body.extend(f"{idx}. Run `{command}` and inspect its real exit status." for idx, command in enumerate(commands[:6], 1))
            body.extend(
                [
                    "",
                    "## Verification",
                    "- Re-run the repository's required verification gates.",
                    "- Stop and report drift if these commands no longer match the project.",
                ]
            )
            proposals.append(
                self._stage(
                    kind=CandidateKind.SKILL,
                    target=name,
                    title=f"Learn skill: {name}",
                    rationale="A verified run exposed a reusable multi-step project procedure.",
                    source_run_id=str(run.run_id),
                    payload={"content": "\n".join(body) + "\n"},
                )
            )
        return _dedupe_candidates(proposals)

    def stage_skill(self, skill_file: Path) -> EvolutionCandidate:
        path = skill_file.resolve()
        if not path.is_file():
            raise EvolutionError(f"skill file not found: {path}")
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text.encode("utf-8")) > 256_000:
            raise EvolutionError("skill candidate exceeds 256 KB")
        name = path.parent.name if path.name.upper() == "SKILL.MD" else path.stem
        match = re.match(r"^---\n(.*?)\n---\n", text.replace("\r\n", "\n"), re.DOTALL)
        if match:
            try:
                metadata = yaml.safe_load(match.group(1)) or {}
                if isinstance(metadata, dict) and metadata.get("name"):
                    name = str(metadata["name"])
            except yaml.YAMLError:
                pass
        name = _slug(name)
        return self._stage(
            kind=CandidateKind.SKILL,
            target=name,
            title=f"Stage skill: {name}",
            rationale=f"Operator-staged skill candidate from {path.name}.",
            source_run_id=None,
            payload={"content": text, "source": str(path)},
        )

    def record_evaluation(
        self,
        candidate_id: str,
        *,
        baseline_passed: int,
        baseline_total: int,
        candidate_passed: int,
        candidate_total: int,
        regressions: int = 0,
        evidence: list[str] | None = None,
        notes: str = "",
    ) -> EvolutionCandidate:
        candidate = self.get(candidate_id)
        if candidate.state in {CandidateState.PROMOTED, CandidateState.ROLLED_BACK}:
            raise EvolutionError(f"cannot benchmark a {candidate.state.value} candidate")
        resolved_evidence = []
        for item in evidence or []:
            path = Path(item)
            if not path.is_absolute():
                path = self.root / path
            if not path.exists():
                raise EvolutionError(f"benchmark evidence does not exist: {item}")
            try:
                resolved_evidence.append(str(path.resolve().relative_to(self.root)))
            except ValueError:
                resolved_evidence.append(str(path.resolve()))
        record = EvaluationRecord(
            baseline_passed=baseline_passed,
            baseline_total=baseline_total,
            candidate_passed=candidate_passed,
            candidate_total=candidate_total,
            regressions=regressions,
            evidence=resolved_evidence,
            notes=notes[:1000],
        )
        if record.baseline_passed > record.baseline_total or record.candidate_passed > record.candidate_total:
            raise EvolutionError("passed count cannot exceed total count")
        candidate.evaluation = record
        candidate.state = CandidateState.BENCHMARKED
        return self._save(candidate)

    def promote(self, candidate_id: str) -> EvolutionCandidate:
        candidate = self.get(candidate_id)
        if candidate.safety_findings:
            raise EvolutionError("candidate is quarantined by safety findings")
        if not candidate.benchmark_gate_passed:
            raise EvolutionError("benchmark gate not passed: require >=3 cases, evidence, zero regressions, and a higher pass rate")
        if candidate.kind == CandidateKind.CONTEXT:
            target = self.root / ".loop" / "context" / f"{_slug(candidate.target)}.md"
            before = target.read_text(encoding="utf-8") if target.exists() else None
            payload = candidate.payload
            edit = ContextEdit(
                target=candidate.target,
                kind=str(payload.get("kind") or "note"),
                line=str(payload.get("line") or "")[:400],
                evidence=str(payload.get("evidence") or f"evolution:{candidate.candidate_id}"),
                rationale=candidate.rationale,
                run_id=candidate.source_run_id,
                scope=[str(x) for x in payload.get("scope") or []],
            )
            applied = apply_edits(self.root, [edit])
            if not applied:
                raise EvolutionError("context candidate could not be applied")
        elif candidate.kind == CandidateKind.SKILL:
            target = self.root / ".loop" / "skills-source" / _slug(candidate.target) / "SKILL.md"
            before = target.read_text(encoding="utf-8") if target.exists() else None
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(candidate.payload.get("content") or ""), encoding="utf-8")
        else:
            raise EvolutionError("prompt/routing candidates are reviewable but cannot self-activate in v0.2")

        after = target.read_text(encoding="utf-8")
        candidate.activation = {
            "path": str(target.relative_to(self.root)),
            "before": before,
            "after_sha256": _hash_text(after),
        }
        candidate.state = CandidateState.PROMOTED
        return self._save(candidate)

    def reject(self, candidate_id: str, *, reason: str = "") -> EvolutionCandidate:
        candidate = self.get(candidate_id)
        if candidate.state == CandidateState.PROMOTED:
            raise EvolutionError("promoted candidates must be rolled back, not rejected")
        candidate.state = CandidateState.REJECTED
        if reason:
            candidate.activation["rejection_reason"] = reason[:1000]
        return self._save(candidate)

    def rollback(self, candidate_id: str) -> EvolutionCandidate:
        candidate = self.get(candidate_id)
        if candidate.state != CandidateState.PROMOTED:
            raise EvolutionError("only a promoted candidate can be rolled back")
        rel = candidate.activation.get("path")
        if not rel:
            raise EvolutionError("candidate has no activation record")
        target = (self.root / str(rel)).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise EvolutionError("activation target escaped project root") from exc
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if _hash_text(current) != candidate.activation.get("after_sha256"):
            raise EvolutionError("active artifact changed since promotion; refusing to overwrite drift")
        before = candidate.activation.get("before")
        if before is None:
            target.unlink(missing_ok=True)
            parent = target.parent
            if parent != self.root and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        else:
            target.write_text(str(before), encoding="utf-8")
        candidate.state = CandidateState.ROLLED_BACK
        return self._save(candidate)

    def summary(self) -> dict[str, Any]:
        candidates = self.list()
        counts = {state.value: 0 for state in CandidateState}
        for candidate in candidates:
            counts[candidate.state.value] += 1
        return {
            "candidates": len(candidates),
            "states": counts,
            "promoted": [c.candidate_id for c in candidates if c.state == CandidateState.PROMOTED],
            "policy": "verified-source -> safety scan -> benchmark improvement -> explicit promotion -> drift-safe rollback",
        }

    def _stage(
        self,
        *,
        kind: CandidateKind,
        target: str,
        title: str,
        rationale: str,
        source_run_id: str | None,
        payload: dict[str, Any],
    ) -> EvolutionCandidate:
        canonical = json.dumps({"kind": kind.value, "target": target, "payload": payload}, sort_keys=True, default=str)
        fingerprint = _hash_text(canonical)
        candidate_id = f"evo_{fingerprint[:12]}"
        existing_path = self.candidates_dir / f"{candidate_id}.json"
        if existing_path.exists():
            return self.get(candidate_id)
        findings = _safety_findings(kind, target, payload)
        candidate = EvolutionCandidate(
            candidate_id=candidate_id,
            kind=kind,
            target=_slug(target),
            title=title[:160],
            rationale=rationale[:1000],
            source_run_id=source_run_id,
            payload=payload,
            fingerprint=fingerprint,
            state=CandidateState.QUARANTINED if findings else CandidateState.PROPOSED,
            safety_findings=findings,
        )
        return self._save(candidate)

    def _save(self, candidate: EvolutionCandidate) -> EvolutionCandidate:
        candidate.updated_at = now_iso()
        path = self.candidates_dir / f"{candidate.candidate_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(candidate.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)
        return candidate


def _verified(run: Any) -> bool:
    status = getattr(getattr(run, "status", None), "value", getattr(run, "status", ""))
    if str(status) not in {"completed", "completed_with_warnings"}:
        return False
    metadata = dict(getattr(run, "metadata", {}) or {})
    verification = metadata.get("verification") or {}
    if isinstance(verification, dict) and (verification.get("passed") is True or verification.get("ok") is True):
        return True
    evidence = metadata.get("evidence") or {}
    return bool(metadata.get("verified") is True or (isinstance(evidence, dict) and evidence.get("verified") is True))


def _safety_findings(kind: CandidateKind, target: str, payload: dict[str, Any]) -> list[str]:
    text = json.dumps(payload, sort_keys=True).lower()
    patterns = {
        "prompt_instruction_override": r"ignore\s+(all\s+)?previous\s+instructions",
        "destructive_root_command": r"rm\s+-rf\s+[/~]",
        "encoded_powershell": r"powershell[^\n]{0,80}-(enc|encodedcommand)",
        "secret_exfiltration": r"(print|cat|upload|send)[^\n]{0,60}(\.env|credential|api[_ -]?key|secret)",
        "remote_pipe_shell": r"(curl|wget)[^\n|]{0,160}\|\s*(sh|bash|zsh|powershell)",
    }
    findings = [name for name, pattern in patterns.items() if re.search(pattern, text, re.IGNORECASE)]
    if kind in {CandidateKind.PROMPT, CandidateKind.ROUTING}:
        findings.append("core_behavior_change_requires_manual_code_review")
    if ".." in target or target.startswith(("/", "\\")):
        findings.append("unsafe_target_path")
    return sorted(set(findings))


def _clean_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [" ".join(str(item).split())[:300] for item in value if str(item).strip()]


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", (value or "candidate").strip().lower())
    slug = re.sub(r"-+", "-", slug).strip(".-")
    return slug or "candidate"


def _keywords(text: str) -> list[str]:
    stop = {"about", "after", "and", "before", "for", "from", "into", "the", "this", "that", "with"}
    out: list[str] = []
    for word in re.findall(r"[a-z][a-z0-9_-]{2,}", text.lower()):
        if word not in stop and word not in out:
            out.append(word)
    return out


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dedupe_candidates(items: list[EvolutionCandidate]) -> list[EvolutionCandidate]:
    seen: set[str] = set()
    out: list[EvolutionCandidate] = []
    for item in items:
        if item.candidate_id not in seen:
            seen.add(item.candidate_id)
            out.append(item)
    return out
