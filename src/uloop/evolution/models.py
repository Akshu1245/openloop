from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


class CandidateKind(str, Enum):
    CONTEXT = "context"
    SKILL = "skill"
    PROMPT = "prompt"
    ROUTING = "routing"


class CandidateState(str, Enum):
    PROPOSED = "proposed"
    QUARANTINED = "quarantined"
    BENCHMARKED = "benchmarked"
    PROMOTED = "promoted"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


class EvaluationRecord(BaseModel):
    baseline_passed: int = Field(ge=0)
    baseline_total: int = Field(ge=1)
    candidate_passed: int = Field(ge=0)
    candidate_total: int = Field(ge=1)
    regressions: int = Field(default=0, ge=0)
    evidence: list[str] = Field(default_factory=list)
    notes: str = ""
    recorded_at: str = Field(default_factory=now_iso)

    @property
    def baseline_rate(self) -> float:
        return self.baseline_passed / self.baseline_total

    @property
    def candidate_rate(self) -> float:
        return self.candidate_passed / self.candidate_total


class EvolutionCandidate(BaseModel):
    candidate_id: str
    kind: CandidateKind
    target: str
    title: str
    rationale: str
    source_run_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str
    state: CandidateState = CandidateState.PROPOSED
    safety_findings: list[str] = Field(default_factory=list)
    evaluation: EvaluationRecord | None = None
    activation: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)

    @property
    def benchmark_gate_passed(self) -> bool:
        evaluation = self.evaluation
        if evaluation is None:
            return False
        if evaluation.baseline_total < 3 or evaluation.candidate_total < 3:
            return False
        if evaluation.regressions:
            return False
        if not evaluation.evidence:
            return False
        return evaluation.candidate_rate > evaluation.baseline_rate
