"""
SEO audit models.

Every finding is tied to a specific check, a specific location, and a
concrete remediation. A finding without a fix is a complaint, not an
audit result.

Deliberately absent: anything resembling a ranking score or traffic
projection. The seo_agent role prompt forbids ranking promises, and the
data model refuses to represent one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


def now_utc() -> datetime:
    return datetime.now(UTC)


class Severity(str, Enum):
    CRITICAL = "critical"  # blocks indexing or breaks the page
    HIGH = "high"  # materially harms discoverability
    MEDIUM = "medium"  # should be fixed
    LOW = "low"  # polish
    INFO = "info"  # observation, not a defect


_SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}


class CheckStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIPPED = "skipped"  # could not run — never silently counted as pass


class Finding(BaseModel):
    finding_id: str = Field(default_factory=lambda: f"seo_{uuid4().hex[:10]}")
    check: str
    severity: Severity
    location: str
    message: str
    remediation: str
    evidence: str | None = None


class CheckResult(BaseModel):
    name: str
    status: CheckStatus
    findings: list[Finding] = Field(default_factory=list)
    skipped_reason: str | None = None


class PageAudit(BaseModel):
    path: str
    title: str | None = None
    meta_description: str | None = None
    canonical: str | None = None
    h1s: list[str] = Field(default_factory=list)
    heading_levels: list[int] = Field(default_factory=list)
    images_total: int = 0
    images_missing_alt: int = 0
    internal_links: list[str] = Field(default_factory=list)
    external_links: list[str] = Field(default_factory=list)
    structured_data_types: list[str] = Field(default_factory=list)
    open_graph: dict[str, str] = Field(default_factory=dict)
    robots_meta: str | None = None
    word_count: int = 0


class SeoReport(BaseModel):
    report_id: str = Field(default_factory=lambda: f"seorep_{uuid4().hex[:10]}")
    root: str
    created_at: datetime = Field(default_factory=now_utc)
    pages: list[PageAudit] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)
    has_sitemap: bool = False
    has_robots: bool = False

    def all_findings(self) -> list[Finding]:
        findings = [f for check in self.checks for f in check.findings]
        return sorted(findings, key=lambda f: _SEVERITY_ORDER[f.severity])

    def counts_by_severity(self) -> dict[str, int]:
        counts = {level.value: 0 for level in Severity}
        for finding in self.all_findings():
            counts[finding.severity.value] += 1
        return counts

    def blocking_findings(self) -> list[Finding]:
        """Findings that should fail a verification gate."""
        return [
            f
            for f in self.all_findings()
            if f.severity in (Severity.CRITICAL, Severity.HIGH)
        ]

    def skipped_checks(self) -> list[CheckResult]:
        """Checks that could not run. Reported explicitly so an audit is
        never mistaken for more coverage than it had."""
        return [c for c in self.checks if c.status == CheckStatus.SKIPPED]
