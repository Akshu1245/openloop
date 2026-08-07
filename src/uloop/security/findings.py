"""
Unified security finding model.

Problem this solves: Gitleaks, Semgrep, Trivy, pip-audit, npm audit and
OSV-Scanner each emit a different JSON shape with different severity
vocabularies. Counting each tool's findings separately produces
double-counted, incomparable numbers and no way to triage.

This module defines one normalized shape, a deterministic dedup key, and
an explicit triage state. Scanner-specific parsing lives in normalizers.py.

Honesty constraints carried from the security_agent role prompt:
  - A finding is never marked remediated without re-verification evidence.
  - "No findings" is only meaningful alongside which scanners actually
    ran; ScanReport tracks coverage explicitly so an empty result can
    never be presented as "the code is secure".
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


def now_utc() -> datetime:
    return datetime.now(UTC)


class FindingSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


_SEVERITY_ORDER = {
    FindingSeverity.CRITICAL: 0,
    FindingSeverity.HIGH: 1,
    FindingSeverity.MEDIUM: 2,
    FindingSeverity.LOW: 3,
    FindingSeverity.INFO: 4,
}

# Each scanner uses its own severity words. One mapping table, visible
# and tunable, rather than scattered conditionals.
_SEVERITY_ALIASES = {
    "critical": FindingSeverity.CRITICAL,
    "error": FindingSeverity.HIGH,
    "high": FindingSeverity.HIGH,
    "moderate": FindingSeverity.MEDIUM,
    "medium": FindingSeverity.MEDIUM,
    "warning": FindingSeverity.MEDIUM,
    "low": FindingSeverity.LOW,
    "minor": FindingSeverity.LOW,
    "info": FindingSeverity.INFO,
    "informational": FindingSeverity.INFO,
    "note": FindingSeverity.INFO,
    "unknown": FindingSeverity.MEDIUM,
    "negligible": FindingSeverity.LOW,
}


def normalize_severity(raw: str | None, *, default: FindingSeverity = FindingSeverity.MEDIUM) -> FindingSeverity:
    """Map a scanner's severity word onto the shared scale.

    Unknown words fall back to MEDIUM rather than being dropped or
    silently treated as INFO -- an unrecognized severity should surface
    for triage, not disappear.
    """
    if not raw:
        return default
    return _SEVERITY_ALIASES.get(str(raw).strip().lower(), default)


class FindingCategory(str, Enum):
    SECRET = "secret"
    VULNERABLE_DEPENDENCY = "vulnerable_dependency"
    CODE_WEAKNESS = "code_weakness"
    MISCONFIGURATION = "misconfiguration"
    LICENSE = "license"
    OTHER = "other"


class TriageState(str, Enum):
    OPEN = "open"
    FALSE_POSITIVE = "false_positive"
    ACCEPTED_RISK = "accepted_risk"
    REMEDIATED = "remediated"


class SecurityFinding(BaseModel):
    finding_id: str = Field(default_factory=lambda: f"sec_{uuid4().hex[:10]}")
    scanner: str
    rule_id: str = ""
    category: FindingCategory = FindingCategory.OTHER
    severity: FindingSeverity = FindingSeverity.MEDIUM
    title: str
    description: str = ""
    location: str = ""
    line: int | None = None
    package: str | None = None
    installed_version: str | None = None
    fixed_version: str | None = None
    identifiers: list[str] = Field(default_factory=list)  # CVE / GHSA / CWE
    remediation: str = ""
    triage: TriageState = TriageState.OPEN
    triage_note: str | None = None
    # Set only by record_remediation(); never by a scanner parser.
    reverified: bool = False
    reverification_evidence: str | None = None
    scanners_reporting: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def track_reporting_scanner(self) -> SecurityFinding:
        if self.scanner and self.scanner not in self.scanners_reporting:
            self.scanners_reporting.append(self.scanner)
        return self

    def dedup_key(self) -> str:
        """Stable identity for the same real issue found by several tools.

        Preference order:
          1. a shared vulnerability identifier (CVE/GHSA) + package
          2. location + line + rule
          3. location + title
        Identifiers are the strongest signal: two scanners reporting
        CVE-2024-1234 in the same package are one issue, not two.
        """
        shared = sorted(
            i.upper() for i in self.identifiers if i.upper().startswith(("CVE-", "GHSA-"))
        )
        if shared and self.package:
            basis = f"id::{shared[0]}::{self.package.lower()}"
        elif shared:
            basis = f"id::{shared[0]}"
        elif self.location and self.line is not None and self.rule_id:
            basis = f"loc::{self.location.lower()}::{self.line}::{self.rule_id.lower()}"
        else:
            basis = f"txt::{self.location.lower()}::{self.title.lower()}"
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]

    def is_open_blocking(self) -> bool:
        return self.triage == TriageState.OPEN and self.severity in (
            FindingSeverity.CRITICAL,
            FindingSeverity.HIGH,
        )


class SbomComponent(BaseModel):
    name: str
    version: str = ""
    ecosystem: str = ""  # pypi | npm | ...
    licenses: list[str] = Field(default_factory=list)
    source_file: str = ""

    def key(self) -> str:
        return f"{self.ecosystem}:{self.name}:{self.version}".lower()


class ScannerRun(BaseModel):
    """What a scanner actually did. Used to state coverage honestly."""

    name: str
    available: bool
    ran: bool = False
    exit_code: int | None = None
    findings_parsed: int = 0
    error: str | None = None
    skipped_reason: str | None = None


class ScanReport(BaseModel):
    report_id: str = Field(default_factory=lambda: f"scan_{uuid4().hex[:10]}")
    root: str
    created_at: datetime = Field(default_factory=now_utc)
    findings: list[SecurityFinding] = Field(default_factory=list)
    scanner_runs: list[ScannerRun] = Field(default_factory=list)
    sbom: list[SbomComponent] = Field(default_factory=list)

    def sorted_findings(self) -> list[SecurityFinding]:
        return sorted(self.findings, key=lambda f: _SEVERITY_ORDER[f.severity])

    def open_findings(self) -> list[SecurityFinding]:
        return [f for f in self.sorted_findings() if f.triage == TriageState.OPEN]

    def blocking_findings(self) -> list[SecurityFinding]:
        return [f for f in self.sorted_findings() if f.is_open_blocking()]

    def counts_by_severity(self) -> dict[str, int]:
        counts = {level.value: 0 for level in FindingSeverity}
        for finding in self.open_findings():
            counts[finding.severity.value] += 1
        return counts

    def scanners_that_ran(self) -> list[str]:
        return [r.name for r in self.scanner_runs if r.ran]

    def scanners_missing(self) -> list[str]:
        return [r.name for r in self.scanner_runs if not r.ran]

    def coverage_statement(self) -> str:
        """The sentence that must accompany any 'no findings' result.

        The security_agent role prompt forbids claiming a codebase is
        secure. This states scanned-versus-not instead.
        """
        ran = self.scanners_that_ran()
        missing = self.scanners_missing()
        parts = [f"Scanners run: {', '.join(ran) if ran else 'none'}."]
        if missing:
            parts.append(f"Not run (unavailable or skipped): {', '.join(missing)}.")
        parts.append(
            "This reports what these scanners found; it is not a statement that the "
            "codebase is secure."
        )
        return " ".join(parts)


def deduplicate(findings: list[SecurityFinding]) -> list[SecurityFinding]:
    """Collapse findings that describe the same issue.

    The surviving record keeps the highest severity seen and records every
    scanner that reported it, so cross-tool agreement is visible rather
    than inflating the count.
    """
    merged: dict[str, SecurityFinding] = {}
    for finding in findings:
        key = finding.dedup_key()
        existing = merged.get(key)
        if existing is None:
            merged[key] = finding.model_copy(deep=True)
            continue
        if _SEVERITY_ORDER[finding.severity] < _SEVERITY_ORDER[existing.severity]:
            existing.severity = finding.severity
        for scanner in finding.scanners_reporting:
            if scanner not in existing.scanners_reporting:
                existing.scanners_reporting.append(scanner)
        for identifier in finding.identifiers:
            if identifier not in existing.identifiers:
                existing.identifiers.append(identifier)
        if not existing.fixed_version and finding.fixed_version:
            existing.fixed_version = finding.fixed_version
        if not existing.remediation and finding.remediation:
            existing.remediation = finding.remediation
    return list(merged.values())


def record_remediation(
    finding: SecurityFinding, *, evidence: str, still_present: bool
) -> SecurityFinding:
    """Mark a finding remediated ONLY with re-verification evidence.

    If the re-scan still reports the issue, the finding stays OPEN. This
    is the one path allowed to set triage=REMEDIATED.
    """
    if not evidence.strip():
        raise ValueError("remediation requires re-verification evidence")
    if still_present:
        finding.triage = TriageState.OPEN
        finding.reverified = True
        finding.reverification_evidence = evidence
        finding.triage_note = "re-scan still reports this finding; not remediated"
        return finding
    finding.triage = TriageState.REMEDIATED
    finding.reverified = True
    finding.reverification_evidence = evidence
    return finding
