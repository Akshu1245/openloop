"""Optional Semgrep / Gitleaks / Trivy integrations (PATH-based)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _which(name: str) -> str | None:
    return shutil.which(name)


def _run(cmd: list[str], cwd: Path, timeout: int = 600) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False)
        return p.returncode, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def run_gitleaks(worktree: Path, evidence_dir: Path) -> dict[str, Any]:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    if not _which("gitleaks"):
        return {"available": False, "findings": 0}
    out_path = evidence_dir / "gitleaks.json"
    code, out = _run(
        ["gitleaks", "detect", "--source", str(worktree), "--report-format", "json", "--report-path", str(out_path), "--no-git"],
        worktree,
    )
    findings = 0
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8") or "[]")
            findings = len(data) if isinstance(data, list) else 0
        except json.JSONDecodeError:
            findings = -1
    return {"available": True, "exit": code, "findings": findings, "report": str(out_path), "log": out[:2000]}


def run_semgrep(worktree: Path, evidence_dir: Path) -> dict[str, Any]:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    if not _which("semgrep"):
        return {"available": False, "findings": 0}
    out_path = evidence_dir / "semgrep.json"
    code, out = _run(
        ["semgrep", "--config", "auto", "--json", "--output", str(out_path)],
        worktree,
        timeout=900,
    )
    findings = 0
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
            findings = len(data.get("results", []))
        except json.JSONDecodeError:
            findings = -1
    return {"available": True, "exit": code, "findings": findings, "report": str(out_path), "log": out[:2000]}


def run_trivy(worktree: Path, evidence_dir: Path) -> dict[str, Any]:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    if not _which("trivy"):
        return {"available": False, "findings": 0}
    out_path = evidence_dir / "trivy.json"
    code, out = _run(
        ["trivy", "fs", "--format", "json", "--output", str(out_path), str(worktree)],
        worktree,
        timeout=900,
    )
    findings = 0
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
            for res in data.get("Results", []) if isinstance(data, dict) else []:
                findings += len(res.get("Vulnerabilities") or [])
                findings += len(res.get("Secrets") or [])
        except json.JSONDecodeError:
            findings = -1
    return {"available": True, "exit": code, "findings": findings, "report": str(out_path), "log": out[:2000]}


def run_security_suite(worktree: Path, evidence_dir: Path, *, gitleaks: bool, semgrep: bool, trivy: bool) -> dict[str, Any]:
    results: dict[str, Any] = {}
    if gitleaks:
        results["gitleaks"] = run_gitleaks(worktree, evidence_dir)
    if semgrep:
        results["semgrep"] = run_semgrep(worktree, evidence_dir)
    if trivy:
        results["trivy"] = run_trivy(worktree, evidence_dir)
    (evidence_dir / "security.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
