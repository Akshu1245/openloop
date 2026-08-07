"""Deterministic discipline gates.

Four principles, four gates, one report. Called from the verification phase and
serialised to `.loop/evidence/<run-id>/discipline.json`, so a discipline failure
is evidence with a path — the same status as a failing test.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from uloop.discipline import diffscan
from uloop.discipline.charter import PRINCIPLES_BY_KEY
from uloop.discipline.ledger import Declarations


@dataclass
class Budget:
    """What "small" means for one bounded task. Deliberately conservative."""

    max_net_added_lines: int = 400
    max_files: int = 25
    max_new_files: int = 8
    max_new_abstractions: int = 6
    trivial_net_lines: int = 12


@dataclass
class Gate:
    name: str
    principle: str
    status: str  # passed | failed | warned | skipped
    detail: str
    findings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("passed", "warned", "skipped")

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "principle": self.principle,
            "status": self.status,
            "detail": self.detail,
            "findings": self.findings[:25],
        }


@dataclass
class DisciplineReport:
    run_id: str
    # gates keep charter order so the report reads like the contract
    gates: list[Gate] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    declarations: dict[str, object] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(gate.ok for gate in self.gates)

    @property
    def failures(self) -> list[Gate]:
        return [gate for gate in self.gates if gate.status == "failed"]

    @property
    def warnings(self) -> list[Gate]:
        return [gate for gate in self.gates if gate.status == "warned"]

    @property
    def score(self) -> int:
        """0–100. A failed gate costs its full weight; a warning costs half."""
        if not self.gates:
            return 0
        weight = 100 / len(self.gates)
        earned = 0.0
        for gate in self.gates:
            if gate.status in ("passed", "skipped"):
                earned += weight
            elif gate.status == "warned":
                earned += weight / 2
        return round(earned)

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "ok": self.ok,
            "score": self.score,
            "gates": [gate.to_dict() for gate in self.gates],
            "stats": self.stats,
            "declarations": self.declarations,
        }

    def render_markdown(self) -> str:
        icon = {"passed": "PASS", "failed": "FAIL", "warned": "WARN", "skipped": "SKIP"}
        lines = [f"# Discipline report — {self.run_id}", "", f"Score: **{self.score}/100**", ""]
        for gate in self.gates:
            principle = PRINCIPLES_BY_KEY.get(gate.principle)
            title = principle.title if principle else gate.principle
            lines.append(f"- `{icon[gate.status]}` **{gate.name}** ({title}) — {gate.detail}")
            lines.extend(f"    - {finding}" for finding in gate.findings[:6])
        return "\n".join(lines)


def evaluate(
    *,
    run_id: str,
    diff: str,
    allowed_files: list[str] | None = None,
    declarations: Declarations | None = None,
    verification_ok: bool | None = None,
    budget: Budget | None = None,
    strict: bool = False,
) -> DisciplineReport:
    """Run all four gates.

    ``strict`` promotes advisory warnings to failures; the engine enables it at
    L3, where nobody is watching the run.
    """
    budget = budget or Budget()
    declarations = declarations or Declarations()
    stats = diffscan.parse_diff(diff)
    report = DisciplineReport(
        run_id=run_id,
        stats={
            "files": len(stats.files),
            "added": stats.added,
            "removed": stats.removed,
            "net": stats.net,
            "new_files": sum(1 for f in stats.files if f.created),
        },
        declarations=declarations.to_dict(),
    )
    trivial = abs(stats.net) <= budget.trivial_net_lines and len(stats.files) <= 1

    # 1. Think before coding — did the host manage its confusion?
    if not stats.files:
        report.gates.append(
            Gate("declaration", "think_before_coding", "skipped", "no diff to reason about")
        )
    elif not declarations.declared:
        report.gates.append(
            Gate(
                "declaration",
                "think_before_coding",
                "warned" if trivial else "failed",
                "no ASSUMPTION/AMBIGUITY declaration for a change of this size",
            )
        )
    elif declarations.unresolved:
        report.gates.append(
            Gate(
                "declaration",
                "think_before_coding",
                "warned",
                f"{len(declarations.unresolved)} unresolved ambiguity — operator input required",
                declarations.unresolved,
            )
        )
    else:
        report.gates.append(
            Gate(
                "declaration",
                "think_before_coding",
                "passed",
                f"{len(declarations.assumptions)} assumption(s), "
                f"{len(declarations.tradeoffs)} tradeoff(s) declared",
            )
        )

    # 2. Simplicity first — size budget, speculative code, abstraction growth.
    simplicity_findings: list[str] = []
    if stats.net > budget.max_net_added_lines:
        simplicity_findings.append(f"net +{stats.net} lines exceeds budget {budget.max_net_added_lines}")
    if len(stats.files) > budget.max_files:
        simplicity_findings.append(f"{len(stats.files)} files touched exceeds budget {budget.max_files}")
    new_files = report.stats["new_files"]
    if new_files > budget.max_new_files:
        simplicity_findings.append(f"{new_files} new files exceeds budget {budget.max_new_files}")
    speculative = diffscan.speculative_findings(stats)
    simplicity_findings.extend(speculative)
    abstractions = diffscan.new_abstractions(stats)
    if len(abstractions) > budget.max_new_abstractions:
        simplicity_findings.append(
            f"{len(abstractions)} new abstractions introduced (budget {budget.max_new_abstractions})"
        )
    if not stats.files:
        report.gates.append(Gate("simplicity", "simplicity_first", "skipped", "no diff"))
    elif simplicity_findings:
        hard = any("exceeds budget" in f for f in simplicity_findings)
        report.gates.append(
            Gate(
                "simplicity",
                "simplicity_first",
                "failed" if hard or strict else "warned",
                "change is larger or more speculative than the bounded task justifies",
                simplicity_findings,
            )
        )
    else:
        report.gates.append(
            Gate(
                "simplicity",
                "simplicity_first",
                "passed",
                f"net +{stats.net} lines across {len(stats.files)} file(s), nothing speculative",
            )
        )

    # 3. Surgical changes — scope creep, orphan comment deletions, reformatting.
    surgical_findings: list[str] = []
    out_of_scope = diffscan.out_of_scope_paths(stats, allowed_files or [])
    surgical_findings.extend(f"out of declared scope: {path}" for path in out_of_scope)
    surgical_findings.extend(diffscan.deleted_comments(stats))
    surgical_findings.extend(f"formatting-only churn: {path}" for path in diffscan.formatting_only_files(stats))
    if not stats.files:
        report.gates.append(Gate("surgical", "surgical_changes", "skipped", "no diff"))
    elif surgical_findings:
        report.gates.append(
            Gate(
                "surgical",
                "surgical_changes",
                "failed" if out_of_scope or strict else "warned",
                "the diff touches code the bounded task did not require",
                surgical_findings,
            )
        )
    else:
        report.gates.append(
            Gate("surgical", "surgical_changes", "passed", "every changed file traces to the declared scope")
        )

    # 4. Goal-driven execution — evidence, not narration.
    if verification_ok is None:
        report.gates.append(Gate("evidence", "goal_driven", "skipped", "verification not run"))
    elif verification_ok:
        report.gates.append(Gate("evidence", "goal_driven", "passed", "deterministic verification passed"))
    else:
        report.gates.append(
            Gate("evidence", "goal_driven", "failed", "verification did not pass — success cannot be claimed")
        )

    return report


def write_report(evidence_dir: Path, report: DisciplineReport) -> Path:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    path = evidence_dir / "discipline.json"
    path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    (evidence_dir / "discipline.md").write_text(report.render_markdown(), encoding="utf-8")
    return path
