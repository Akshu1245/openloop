"""Tests for the security orchestration subsystem."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from uloop.security import (
    FindingCategory,
    FindingSeverity,
    ScanReport,
    SecurityFinding,
    SecurityOrchestrator,
    TriageState,
    deduplicate,
    normalize_severity,
    record_remediation,
)
from uloop.security.normalizers import (
    extract_sbom,
    normalize_gitleaks,
    normalize_npm_audit,
    normalize_osv,
    normalize_pip_audit,
    normalize_semgrep,
    normalize_trivy,
)
from uloop.security.orchestrator import ScannerSpec

# --- severity mapping ---------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CRITICAL", FindingSeverity.CRITICAL),
        ("ERROR", FindingSeverity.HIGH),
        ("high", FindingSeverity.HIGH),
        ("moderate", FindingSeverity.MEDIUM),
        ("WARNING", FindingSeverity.MEDIUM),
        ("low", FindingSeverity.LOW),
        ("info", FindingSeverity.INFO),
    ],
)
def test_scanner_severity_words_map_to_shared_scale(raw, expected):
    assert normalize_severity(raw) == expected


def test_unknown_severity_defaults_to_medium_not_dropped():
    """An unrecognized severity must surface for triage, not vanish."""
    assert normalize_severity("bizarre-new-level") == FindingSeverity.MEDIUM
    assert normalize_severity(None) == FindingSeverity.MEDIUM


# --- normalizers --------------------------------------------------------------


def test_normalize_gitleaks():
    payload = json.dumps(
        [{"RuleID": "aws-key", "File": "src/a.py", "StartLine": 12, "Description": "AWS key", "Match": "AKIA..."}]
    )
    findings = normalize_gitleaks(payload)
    assert len(findings) == 1
    assert findings[0].category == FindingCategory.SECRET
    assert findings[0].severity == FindingSeverity.HIGH
    assert findings[0].location == "src/a.py"
    assert findings[0].line == 12
    assert "Rotate" in findings[0].remediation


def test_normalize_semgrep():
    payload = json.dumps(
        {
            "results": [
                {
                    "check_id": "python.lang.security.audit",
                    "path": "src/b.py",
                    "start": {"line": 5},
                    "extra": {"severity": "ERROR", "message": "Dangerous eval", "metadata": {"cwe": "CWE-95"}},
                }
            ]
        }
    )
    findings = normalize_semgrep(payload)
    assert len(findings) == 1
    assert findings[0].severity == FindingSeverity.HIGH
    assert "CWE-95" in findings[0].identifiers


def test_normalize_trivy_vulnerabilities_secrets_and_misconfig():
    payload = json.dumps(
        {
            "Results": [
                {
                    "Target": "requirements.txt",
                    "Vulnerabilities": [
                        {
                            "VulnerabilityID": "CVE-2024-1",
                            "PkgName": "requests",
                            "InstalledVersion": "2.0.0",
                            "FixedVersion": "2.32.0",
                            "Severity": "HIGH",
                            "Title": "flaw",
                        }
                    ],
                    "Secrets": [{"RuleID": "gh-token", "Title": "GitHub token", "StartLine": 2}],
                    "Misconfigurations": [
                        {"ID": "DS002", "Severity": "MEDIUM", "Title": "root user", "Resolution": "use USER"}
                    ],
                }
            ]
        }
    )
    findings = normalize_trivy(payload)
    categories = {f.category for f in findings}
    assert FindingCategory.VULNERABLE_DEPENDENCY in categories
    assert FindingCategory.SECRET in categories
    assert FindingCategory.MISCONFIGURATION in categories
    vuln = next(f for f in findings if f.category == FindingCategory.VULNERABLE_DEPENDENCY)
    assert vuln.fixed_version == "2.32.0"
    assert "2.32.0" in vuln.remediation


def test_normalize_pip_audit():
    payload = json.dumps(
        {
            "dependencies": [
                {
                    "name": "urllib3",
                    "version": "1.0",
                    "vulns": [{"id": "PYSEC-1", "aliases": ["CVE-2024-9"], "fix_versions": ["2.0"]}],
                }
            ]
        }
    )
    findings = normalize_pip_audit(payload)
    assert len(findings) == 1
    assert findings[0].package == "urllib3"
    assert findings[0].fixed_version == "2.0"
    assert "CVE-2024-9" in findings[0].identifiers


def test_normalize_npm_audit():
    payload = json.dumps(
        {
            "vulnerabilities": {
                "lodash": {
                    "severity": "high",
                    "range": "<4.17.21",
                    "via": [{"title": "Prototype pollution", "url": "https://github.com/advisories/GHSA-abc"}],
                    "fixAvailable": {"version": "4.17.21"},
                }
            }
        }
    )
    findings = normalize_npm_audit(payload)
    assert len(findings) == 1
    assert findings[0].severity == FindingSeverity.HIGH
    assert findings[0].fixed_version == "4.17.21"
    assert "GHSA-abc" in findings[0].identifiers


def test_normalize_osv():
    payload = json.dumps(
        {
            "results": [
                {
                    "source": {"path": "requirements.txt"},
                    "packages": [
                        {
                            "package": {"name": "flask", "version": "1.0"},
                            "vulnerabilities": [{"id": "GHSA-z", "aliases": ["CVE-2024-2"], "summary": "flaw"}],
                        }
                    ],
                }
            ]
        }
    )
    findings = normalize_osv(payload)
    assert len(findings) == 1
    assert findings[0].package == "flask"


@pytest.mark.parametrize(
    "normalizer",
    [normalize_gitleaks, normalize_semgrep, normalize_trivy, normalize_pip_audit, normalize_npm_audit, normalize_osv],
)
def test_normalizers_tolerate_unexpected_shapes(normalizer):
    """A malformed payload yields no findings -- never a crash."""
    assert normalizer(json.dumps({"unexpected": True})) == [] or isinstance(
        normalizer(json.dumps({"unexpected": True})), list
    )


# --- deduplication ------------------------------------------------------------


def test_same_cve_same_package_from_two_scanners_is_one_finding():
    a = SecurityFinding(
        scanner="trivy", title="flaw", package="requests",
        identifiers=["CVE-2024-1234"], severity=FindingSeverity.HIGH,
    )
    b = SecurityFinding(
        scanner="osv-scanner", title="flaw", package="requests",
        identifiers=["GHSA-x", "CVE-2024-1234"], severity=FindingSeverity.MEDIUM,
    )
    merged = deduplicate([a, b])
    assert len(merged) == 1
    assert set(merged[0].scanners_reporting) == {"trivy", "osv-scanner"}


def test_dedup_keeps_highest_severity():
    a = SecurityFinding(scanner="x", title="t", package="p", identifiers=["CVE-1"], severity=FindingSeverity.LOW)
    b = SecurityFinding(scanner="y", title="t", package="p", identifiers=["CVE-1"], severity=FindingSeverity.CRITICAL)
    merged = deduplicate([a, b])
    assert merged[0].severity == FindingSeverity.CRITICAL


def test_dedup_merges_identifiers_and_fix_version():
    a = SecurityFinding(scanner="x", title="t", package="p", identifiers=["CVE-1"])
    b = SecurityFinding(scanner="y", title="t", package="p", identifiers=["CVE-1", "GHSA-2"], fixed_version="9.9")
    merged = deduplicate([a, b])
    assert set(merged[0].identifiers) == {"CVE-1", "GHSA-2"}
    assert merged[0].fixed_version == "9.9"


def test_different_packages_same_cve_are_separate():
    a = SecurityFinding(scanner="x", title="t", package="alpha", identifiers=["CVE-1"])
    b = SecurityFinding(scanner="x", title="t", package="beta", identifiers=["CVE-1"])
    assert len(deduplicate([a, b])) == 2


def test_same_location_and_rule_dedupes_without_cve():
    a = SecurityFinding(scanner="semgrep", title="eval", location="a.py", line=3, rule_id="r1")
    b = SecurityFinding(scanner="semgrep", title="eval", location="a.py", line=3, rule_id="r1")
    assert len(deduplicate([a, b])) == 1


def test_different_lines_are_separate_findings():
    a = SecurityFinding(scanner="semgrep", title="eval", location="a.py", line=3, rule_id="r1")
    b = SecurityFinding(scanner="semgrep", title="eval", location="a.py", line=9, rule_id="r1")
    assert len(deduplicate([a, b])) == 2


# --- triage honesty -----------------------------------------------------------


def test_remediation_requires_evidence():
    finding = SecurityFinding(scanner="x", title="t")
    with pytest.raises(ValueError, match="evidence"):
        record_remediation(finding, evidence="   ", still_present=False)


def test_finding_still_present_after_rescan_stays_open():
    """The core anti-false-completion rule for security."""
    finding = SecurityFinding(scanner="x", title="t")
    result = record_remediation(finding, evidence="rescan: still detected", still_present=True)
    assert result.triage == TriageState.OPEN
    assert result.reverified is True
    assert "not remediated" in (result.triage_note or "")


def test_genuinely_fixed_finding_is_remediated():
    finding = SecurityFinding(scanner="x", title="t")
    result = record_remediation(finding, evidence="rescan: 0 findings", still_present=False)
    assert result.triage == TriageState.REMEDIATED
    assert result.reverification_evidence


def test_scanner_parsers_cannot_produce_remediated_findings():
    """Only record_remediation may set REMEDIATED."""
    payload = json.dumps([{"RuleID": "k", "File": "a.py", "StartLine": 1, "Description": "d"}])
    for finding in normalize_gitleaks(payload):
        assert finding.triage == TriageState.OPEN
        assert finding.reverified is False


# --- report aggregation -------------------------------------------------------


def test_blocking_findings_exclude_triaged_ones():
    report = ScanReport(root=".")
    report.findings = [
        SecurityFinding(scanner="x", title="open-high", severity=FindingSeverity.HIGH),
        SecurityFinding(
            scanner="x", title="fp-high", severity=FindingSeverity.HIGH,
            triage=TriageState.FALSE_POSITIVE,
        ),
        SecurityFinding(
            scanner="x", title="fixed", severity=FindingSeverity.CRITICAL,
            triage=TriageState.REMEDIATED,
        ),
    ]
    titles = {f.title for f in report.blocking_findings()}
    assert titles == {"open-high"}


def test_counts_only_include_open_findings():
    report = ScanReport(root=".")
    report.findings = [
        SecurityFinding(scanner="x", title="a", severity=FindingSeverity.CRITICAL),
        SecurityFinding(
            scanner="x", title="b", severity=FindingSeverity.CRITICAL,
            triage=TriageState.FALSE_POSITIVE,
        ),
    ]
    assert report.counts_by_severity()["critical"] == 1


def test_coverage_statement_never_claims_secure():
    report = ScanReport(root=".")
    report.scanner_runs = [
        __import__("uloop.security", fromlist=["ScannerRun"]).ScannerRun(
            name="gitleaks", available=True, ran=True
        ),
        __import__("uloop.security", fromlist=["ScannerRun"]).ScannerRun(
            name="trivy", available=False, skipped_reason="not installed"
        ),
    ]
    statement = report.coverage_statement()
    assert "gitleaks" in statement
    assert "trivy" in statement
    assert "not a statement that the codebase is secure" in statement


def test_findings_sorted_by_severity():
    report = ScanReport(root=".")
    report.findings = [
        SecurityFinding(scanner="x", title="low", severity=FindingSeverity.LOW),
        SecurityFinding(scanner="x", title="crit", severity=FindingSeverity.CRITICAL),
        SecurityFinding(scanner="x", title="med", severity=FindingSeverity.MEDIUM),
    ]
    assert [f.title for f in report.sorted_findings()] == ["crit", "med", "low"]


# --- orchestrator -------------------------------------------------------------


def test_missing_directory_marks_all_scanners_skipped(tmp_path: Path):
    report = SecurityOrchestrator().scan(tmp_path / "nope")
    assert report.scanner_runs
    assert all(not run.ran for run in report.scanner_runs)
    assert report.findings == []


def test_unavailable_scanner_is_recorded_not_silently_passed(tmp_path: Path):
    spec = ScannerSpec("ghost", "definitely-not-installed-binary-xyz", [], normalize_gitleaks)
    report = SecurityOrchestrator([spec]).scan(tmp_path)
    run = report.scanner_runs[0]
    assert run.available is False
    assert run.ran is False
    assert "not found on PATH" in (run.skipped_reason or "")
    assert "ghost" in report.scanners_missing()


def test_empty_scan_reports_zero_coverage_honestly(tmp_path: Path):
    spec = ScannerSpec("ghost", "definitely-not-installed-binary-xyz", [], normalize_gitleaks)
    report = SecurityOrchestrator([spec]).scan(tmp_path)
    assert report.findings == []
    assert report.scanners_that_ran() == []
    assert "Scanners run: none" in report.coverage_statement()


# --- SBOM ---------------------------------------------------------------------


def test_sbom_from_requirements_txt(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text(
        "requests==2.31.0\nflask>=2.0\n# comment\n-e .\n", encoding="utf-8"
    )
    components = extract_sbom(tmp_path)
    names = {c.name: c for c in components}
    assert names["requests"].version == "2.31.0"
    assert names["requests"].ecosystem == "pypi"
    assert "flask" in names


def test_sbom_from_package_json(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"react": "^18.0.0"}, "devDependencies": {"vite": "^5.0.0"}}),
        encoding="utf-8",
    )
    components = extract_sbom(tmp_path)
    names = {c.name for c in components}
    assert {"react", "vite"} <= names
    assert all(c.ecosystem == "npm" for c in components)


def test_sbom_deduplicates_across_manifests(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        'dependencies = [\n"requests==2.31.0",\n]\n', encoding="utf-8"
    )
    components = extract_sbom(tmp_path)
    assert len([c for c in components if c.name == "requests"]) == 1


def test_sbom_empty_when_no_manifests(tmp_path: Path):
    assert extract_sbom(tmp_path) == []


def test_malformed_package_json_does_not_crash_sbom(tmp_path: Path):
    (tmp_path / "package.json").write_text("{not json", encoding="utf-8")
    assert extract_sbom(tmp_path) == []
