"""
Answer-Engine Optimization (AEO) models.

AEO targets being correctly quoted by AI answer engines and featured
snippets. That rewards factual clarity, self-contained answers, and
visible provenance — not keyword density.

Design constraint carried from the aeo_agent role prompt: this subsystem
must never encourage fabricated authority. It checks whether provenance
signals are *present and consistent*; it can never verify that a stated
author or date is truthful, and it says so rather than implying it can.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


def now_utc() -> datetime:
    return datetime.now(UTC)


class AeoSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


_ORDER = {
    AeoSeverity.CRITICAL: 0,
    AeoSeverity.HIGH: 1,
    AeoSeverity.MEDIUM: 2,
    AeoSeverity.LOW: 3,
    AeoSeverity.INFO: 4,
}


class AeoCheckStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIPPED = "skipped"


class AeoFinding(BaseModel):
    finding_id: str = Field(default_factory=lambda: f"aeo_{uuid4().hex[:10]}")
    check: str
    severity: AeoSeverity
    location: str
    message: str
    remediation: str
    evidence: str | None = None


class AeoCheckResult(BaseModel):
    name: str
    status: AeoCheckStatus
    findings: list[AeoFinding] = Field(default_factory=list)
    skipped_reason: str | None = None


class QuestionBlock(BaseModel):
    """A question-shaped heading and the text that answers it."""

    question: str
    heading_level: int
    answer_text: str = ""
    answer_word_count: int = 0
    first_sentence: str = ""
    self_contained: bool = False
    location: str = ""


class PageAeoAudit(BaseModel):
    path: str
    title: str | None = None
    entity_names: list[str] = Field(default_factory=list)
    question_blocks: list[QuestionBlock] = Field(default_factory=list)
    faq_schema_questions: list[str] = Field(default_factory=list)
    structured_data_types: list[str] = Field(default_factory=list)
    has_author: bool = False
    has_date: bool = False
    date_value: str | None = None
    heading_texts: list[str] = Field(default_factory=list)
    word_count: int = 0


class AeoReport(BaseModel):
    report_id: str = Field(default_factory=lambda: f"aeorep_{uuid4().hex[:10]}")
    root: str
    created_at: datetime = Field(default_factory=now_utc)
    pages: list[PageAeoAudit] = Field(default_factory=list)
    checks: list[AeoCheckResult] = Field(default_factory=list)

    def all_findings(self) -> list[AeoFinding]:
        findings = [f for check in self.checks for f in check.findings]
        return sorted(findings, key=lambda f: _ORDER[f.severity])

    def counts_by_severity(self) -> dict[str, int]:
        counts = {level.value: 0 for level in AeoSeverity}
        for finding in self.all_findings():
            counts[finding.severity.value] += 1
        return counts

    def blocking_findings(self) -> list[AeoFinding]:
        return [
            f
            for f in self.all_findings()
            if f.severity in (AeoSeverity.CRITICAL, AeoSeverity.HIGH)
        ]

    def skipped_checks(self) -> list[AeoCheckResult]:
        return [c for c in self.checks if c.status == AeoCheckStatus.SKIPPED]
