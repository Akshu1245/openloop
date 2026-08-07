"""
Security orchestration.

Runs whichever scanners are actually installed, normalizes every output
into the shared finding shape, deduplicates across tools, and reports
coverage explicitly.

The coverage reporting is the point. A scan that found nothing because no
scanner was installed must never look like a scan that found nothing
because the code is clean.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from uloop.security.findings import (
    ScannerRun,
    ScanReport,
    SecurityFinding,
    deduplicate,
)
from uloop.security.normalizers import (
    extract_sbom,
    normalize_gitleaks,
    normalize_osv,
    normalize_pip_audit,
    normalize_semgrep,
    normalize_trivy,
)


@dataclass
class ScannerSpec:
    name: str
    binary: str
    args: list[str]
    normalizer: object
    timeout: int = 600
    # Scanners that legitimately exit non-zero when they find something.
    nonzero_on_findings: bool = True


def _which(binary: str) -> str | None:
    return shutil.which(binary)


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    except OSError as exc:
        return 127, "", str(exc)


def default_scanners() -> list[ScannerSpec]:
    """The optional scanner set. All are opt-in by installation: Open Loop
    never bundles or requires them."""
    return [
        ScannerSpec("gitleaks", "gitleaks",
                    ["detect", "--no-git", "--report-format", "json", "--report-path", "-"],
                    normalize_gitleaks),
        ScannerSpec("semgrep", "semgrep", ["--config", "auto", "--json", "--quiet"],
                    normalize_semgrep, timeout=900),
        ScannerSpec("trivy", "trivy", ["fs", "--format", "json", "--quiet", "."],
                    normalize_trivy, timeout=900),
        ScannerSpec("pip-audit", "pip-audit", ["--format", "json"], normalize_pip_audit),
        ScannerSpec("osv-scanner", "osv-scanner", ["--format", "json", "-r", "."],
                    normalize_osv),
    ]


class SecurityOrchestrator:
    def __init__(self, scanners: list[ScannerSpec] | None = None) -> None:
        self.scanners = scanners if scanners is not None else default_scanners()

    def scan(self, root: Path, *, include_sbom: bool = True) -> ScanReport:
        root = Path(root)
        report = ScanReport(root=str(root))

        if not root.is_dir():
            report.scanner_runs = [
                ScannerRun(
                    name=spec.name,
                    available=False,
                    skipped_reason=f"target directory not found: {root}",
                )
                for spec in self.scanners
            ]
            return report

        raw_findings: list[SecurityFinding] = []
        for spec in self.scanners:
            if not _which(spec.binary):
                report.scanner_runs.append(
                    ScannerRun(
                        name=spec.name,
                        available=False,
                        skipped_reason=f"'{spec.binary}' not found on PATH; install it to enable this check",
                    )
                )
                continue

            code, stdout, stderr = _run([spec.binary, *spec.args], root, spec.timeout)
            run = ScannerRun(name=spec.name, available=True, ran=True, exit_code=code)
            try:
                parsed = spec.normalizer(stdout) if stdout.strip() else []
            except Exception as exc:  # noqa: BLE001 -- never let one parser abort the scan
                run.error = f"could not parse {spec.name} output: {exc}"
                parsed = []
            if not parsed and code not in (0, 1) and not run.error:
                run.error = (stderr or "").strip()[:300] or f"exit {code}"
            run.findings_parsed = len(parsed)
            raw_findings.extend(parsed)
            report.scanner_runs.append(run)

        report.findings = deduplicate(raw_findings)
        if include_sbom:
            report.sbom = extract_sbom(root)
        return report
