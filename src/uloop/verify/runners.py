"""Deterministic verification runners with honest unavailable reporting."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from uloop.config import VerifyConfig
from uloop.hosts.util import which as host_which
from uloop.models import GoalCriterion, VerificationResult
from uloop.security.redaction import redact_text
from uloop.security.scanners import run_security_suite
from uloop.verify.anti_cheat import scan_evidence_file, write_anti_cheat_report
from uloop.verify.git_evidence import collect_diff, write_diff_evidence
from uloop.verify.implementation import classify_changed_files, collect_implementation_evidence


def _which(name: str) -> str | None:
    """Prefer host-aware which (PATH + venv sibling of sys.executable)."""
    return host_which(name) or shutil.which(name)


def _python_module_cmd(module: str, *args: str) -> list[str] | None:
    """Build ``[sys.executable, '-m', module, ...]`` when the module is
    importable under the current interpreter. Used when a tool is installed
    into the active venv but its console script is not on PATH (common when
    the control plane itself was launched via ``python -m``)."""
    try:
        __import__(module)
    except Exception:  # noqa: BLE001 -- any import failure means unavailable
        return None
    return [sys.executable, "-m", module, *args]



def _check(
    tool: str,
    *,
    required: bool,
    available: bool,
    executed: bool = False,
    passed: bool | None = None,
    reason: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "tool": tool,
        "required": required,
        "available": available,
        "executed": executed,
        "passed": passed,
    }
    if reason:
        data["reason"] = reason
    data.update(extra)
    return data


def _unavailable(tool: str, *, required: bool = False, reason: str = "Executable not found on PATH") -> dict[str, Any]:
    return _check(tool, required=required, available=False, executed=False, passed=None, reason=reason)


def _run(cmd: list[str], cwd: Path, timeout: int = 300) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False
        )
        combined = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
        # Verifier output (test runners, linters, build tools) can echo
        # environment dumps, stack traces, or config values that happen
        # to contain real secrets. This is evidence written to disk and
        # persisted into run state -- redact it the same way host output
        # already is (see security/redaction.py), applied once here so
        # every caller of _run() is covered rather than redacting
        # piecemeal at each write site.
        return p.returncode, redact_text(combined)
    except Exception as exc:  # noqa: BLE001
        return 1, redact_text(str(exc))


def detect_stack(worktree: Path) -> list[str]:
    stack: list[str] = []
    mapping = {
        "python": ["pyproject.toml", "requirements.txt", "setup.py"],
        "node": ["package.json"],
        "rust": ["Cargo.toml"],
        "go": ["go.mod"],
        "java_maven": ["pom.xml"],
        "java_gradle": ["build.gradle", "build.gradle.kts"],
        "docker": ["Dockerfile", "docker-compose.yml", "compose.yml"],
        "ci": [".github/workflows"],
    }
    for name, files in mapping.items():
        if any((worktree / f).exists() for f in files):
            stack.append(name)
    return stack


def _iter_check_blocks(checks: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten check dicts that expose required/available/passed."""
    out: list[dict[str, Any]] = []
    for key, block in checks.items():
        if key in ("stack", "git", "implementation", "acceptance", "goal_criteria"):
            continue
        if isinstance(block, dict) and "available" in block and "required" in block:
            out.append(block)
        elif key == "security" and isinstance(block, dict):
            for sub in block.values():
                if isinstance(sub, dict) and "available" in sub and "required" in sub:
                    out.append(sub)
        elif key == "anti_cheat" and isinstance(block, dict) and "available" in block:
            out.append(block)
    return out


def aggregate_ok(checks: dict[str, Any], *, block_unavailable_required: bool = True) -> tuple[bool, list[str], list[str]]:
    """ok = all(required and available ⇒ passed is True); unavailable required may block."""
    failures: list[str] = []
    warnings: list[str] = []
    blocks = _iter_check_blocks(checks)
    for block in blocks:
        tool = str(block.get("tool") or "check")
        required = bool(block.get("required"))
        available = bool(block.get("available"))
        passed = block.get("passed")
        if not required:
            if available and passed is False:
                warnings.append(f"{tool}_failed_optional")
            continue
        if not available:
            if block_unavailable_required:
                failures.append(f"{tool}_unavailable_required")
            else:
                warnings.append(f"{tool}_unavailable")
            continue
        if passed is not True:
            failures.append(f"{tool}_failed" if passed is False else f"{tool}_not_passed")
    ok = all(b.get("passed") is True for b in blocks if b.get("required") and b.get("available"))
    if block_unavailable_required and any(b.get("required") and not b.get("available") for b in blocks):
        ok = False
    return ok, failures, warnings


def run_verification(
    worktree: Path,
    evidence_dir: Path,
    cfg: VerifyConfig,
    acceptance: list[str] | None = None,
    *,
    goal_criteria: list[GoalCriterion] | None = None,
    host_executed: bool = True,
    coding_goal: bool = False,
) -> VerificationResult:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    checks: dict[str, Any] = {"stack": detect_stack(worktree)}
    failures: list[str] = []
    warnings: list[str] = []
    anti: list[str] = []
    paths: list[str] = []

    diff_path = write_diff_evidence(worktree, evidence_dir)
    paths.append(str(diff_path))
    diff_meta = collect_diff(worktree)
    checks["git"] = diff_meta

    impl = collect_implementation_evidence(worktree)
    # Prefer worktree classification; also merge root-relative names
    classified = classify_changed_files(list(diff_meta.get("changed_files") or []))
    checks["implementation"] = {
        **classified,
        "changed_file_count": classified.get("changed_file_count")
        or impl.get("changed_file_count")
        or len(classified.get("changed_files") or []),
        "changed_lines": int(diff_meta.get("changed_lines") or impl.get("changed_lines") or 0),
    }

    if cfg.anti_cheat:
        anti = scan_evidence_file(diff_path)
        report = write_anti_cheat_report(evidence_dir, anti, diff_path)
        paths.append(str(report))
        checks["anti_cheat"] = _check(
            "anti_cheat",
            required=cfg.anti_cheat_required,
            available=True,
            executed=True,
            passed=len(anti) == 0,
            violations=anti,
            report=str(report),
        )
        if anti and cfg.anti_cheat_required:
            failures.extend(f"anti_cheat:{v}" for v in anti)
        elif anti:
            warnings.extend(f"anti_cheat:{v}" for v in anti)
    else:
        checks["anti_cheat"] = _check(
            "anti_cheat",
            required=False,
            available=True,
            executed=False,
            passed=True,
            reason="anti_cheat disabled",
            violations=[],
        )

    stack = checks["stack"]

    if cfg.run_unit_tests:
        if "python" in stack:
            pytest_bin = _which("pytest")
            pytest_cmd = (
                [pytest_bin, "-q", "--tb=no"]
                if pytest_bin
                else _python_module_cmd("pytest", "-q", "--tb=no")
            )
            if pytest_cmd:
                code, out = _run(pytest_cmd, worktree, timeout=600)
                (evidence_dir / "pytest.txt").write_text(out, encoding="utf-8")
                paths.append(str(evidence_dir / "pytest.txt"))
                checks["pytest"] = _check(
                    "pytest",
                    required=cfg.unit_tests_required,
                    available=True,
                    executed=True,
                    passed=code == 0,
                    exit=code,
                    command=pytest_cmd,
                )
                if code != 0 and cfg.unit_tests_required:
                    failures.append("pytest_failed")
                elif code != 0:
                    warnings.append("pytest_failed_optional")
            else:
                checks["pytest"] = _unavailable("pytest", required=cfg.unit_tests_required)
                if cfg.unit_tests_required and cfg.block_unavailable_required:
                    failures.append("pytest_unavailable_required")
                else:
                    warnings.append("pytest_not_installed")

        if "node" in stack:
            npm = "pnpm" if _which("pnpm") else ("npm" if _which("npm") else None)
            if npm:
                code, out = _run([npm, "test", "--if-present"], worktree, timeout=600)
                (evidence_dir / "npm_test.txt").write_text(out, encoding="utf-8")
                checks["npm_test"] = _check(
                    npm,
                    required=cfg.unit_tests_required,
                    available=True,
                    executed=True,
                    passed=code == 0,
                    exit=code,
                )
                if code != 0 and cfg.unit_tests_required:
                    failures.append("npm_test_failed")
                elif code != 0:
                    warnings.append("npm_test_failed_or_missing")
            else:
                checks["npm_test"] = _unavailable("npm", required=cfg.unit_tests_required)

    if cfg.run_lint and "python" in stack:
        ruff_bin = _which("ruff")
        ruff_cmd = (
            [ruff_bin, "check", "."]
            if ruff_bin
            else _python_module_cmd("ruff", "check", ".")
        )
        if ruff_cmd:
            code, out = _run(ruff_cmd, worktree)
            (evidence_dir / "ruff.txt").write_text(out, encoding="utf-8")
            checks["ruff"] = _check(
                "ruff",
                required=cfg.lint_required,
                available=True,
                executed=True,
                passed=code == 0,
                exit=code,
                command=ruff_cmd,
            )
            if code != 0 and cfg.lint_required:
                failures.append("ruff_failed")
            elif code != 0:
                warnings.append("ruff_issues")
        else:
            checks["ruff"] = _unavailable("ruff", required=cfg.lint_required)
            if cfg.lint_required and cfg.block_unavailable_required:
                failures.append("ruff_unavailable_required")


    if cfg.run_typecheck:
        if "python" in stack:
            if _which("mypy"):
                code, out = _run(["mypy", "."], worktree)
                checks["mypy"] = _check(
                    "mypy",
                    required=cfg.typecheck_required,
                    available=True,
                    executed=True,
                    passed=code == 0,
                    exit=code,
                )
                if code != 0 and cfg.typecheck_required:
                    failures.append("mypy_failed")
                elif code != 0:
                    warnings.append("mypy_issues")
            else:
                checks["mypy"] = _unavailable("mypy", required=cfg.typecheck_required)
        if "node" in stack and (worktree / "tsconfig.json").exists():
            if _which("npx"):
                code, out = _run(["npx", "tsc", "--noEmit"], worktree, timeout=600)
                checks["tsc"] = _check(
                    "tsc",
                    required=cfg.typecheck_required,
                    available=True,
                    executed=True,
                    passed=code == 0,
                    exit=code,
                )
                if code != 0 and cfg.typecheck_required:
                    failures.append("tsc_failed")
                elif code != 0:
                    warnings.append("tsc_issues")
            else:
                checks["tsc"] = _unavailable("npx", required=cfg.typecheck_required)

    if cfg.run_build and "node" in stack and _which("npm"):
        code, out = _run(["npm", "run", "build", "--if-present"], worktree, timeout=900)
        checks["build"] = _check(
            "npm",
            required=cfg.build_required,
            available=True,
            executed=True,
            passed=code == 0,
            exit=code,
        )
        if code != 0 and cfg.build_required:
            failures.append("build_failed")
        elif code != 0:
            warnings.append("build_failed_or_missing")

    sec_flags = {
        "gitleaks": (cfg.run_secret_scan, cfg.secret_scan_required),
        "semgrep": (cfg.run_semgrep, cfg.semgrep_required),
        "trivy": (cfg.run_trivy, cfg.trivy_required),
    }
    if any(enabled for enabled, _req in sec_flags.values()):
        sec = run_security_suite(
            worktree,
            evidence_dir / "security",
            gitleaks=sec_flags["gitleaks"][0],
            semgrep=sec_flags["semgrep"][0],
            trivy=sec_flags["trivy"][0],
        )
        for tool, block in list(sec.items()):
            _enabled, required = sec_flags.get(tool, (False, False))
            if isinstance(block, dict) and not block.get("available", True):
                sec[tool] = _unavailable(tool, required=required)
                if required and cfg.block_unavailable_required:
                    failures.append(f"{tool}_unavailable_required")
                else:
                    warnings.append(f"{tool}_unavailable")
            elif isinstance(block, dict) and block.get("available"):
                findings = int(block.get("findings") or 0)
                sec[tool] = _check(
                    tool,
                    required=required,
                    available=True,
                    executed=True,
                    passed=findings == 0,
                    findings=findings,
                    report=block.get("report"),
                )
                if findings > 0 and required:
                    failures.append(f"{tool}_findings:{findings}")
                elif findings > 0:
                    warnings.append(f"{tool}_findings:{findings}")
        checks["security"] = sec

    if cfg.run_a11y:
        if _which("pa11y"):
            checks["a11y"] = _check(
                "pa11y",
                required=cfg.a11y_required,
                available=True,
                executed=False,
                passed=None if cfg.a11y_required else True,
                reason="No target URL configured for pa11y in this run",
                findings=0,
            )
            warnings.append("a11y_no_target_url")
        elif _which("npx"):
            checks["a11y"] = _check(
                "axe-core/playwright",
                required=cfg.a11y_required,
                available=True,
                executed=False,
                passed=None if cfg.a11y_required else True,
                reason="Browser a11y harness not configured for this repository",
                findings=0,
            )
        else:
            checks["a11y"] = _unavailable("pa11y|axe-core", required=cfg.a11y_required)
            checks["a11y"]["findings"] = 0

    if _which("playwright") or (_which("npx") and (worktree / "node_modules" / "playwright").exists()):
        checks["screenshots"] = _check(
            "playwright",
            required=False,
            available=True,
            executed=False,
            passed=True,
            reason="Screenshot capture not requested for this verification pass",
        )
    else:
        checks["screenshots"] = _unavailable("playwright", required=False)

    # Coding tasks: missing implementation is a hard failure signal (surfaced via goal criteria too)
    if coding_goal and host_executed and not checks["implementation"].get("implementation_changed"):
        failures.append("implementation_unchanged")

    # Aggregate tool checks first (excluding goal criteria circularity)
    ok, agg_failures, agg_warnings = aggregate_ok(
        checks, block_unavailable_required=cfg.block_unavailable_required
    )
    for f in agg_failures:
        if f not in failures:
            failures.append(f)
    for w in agg_warnings:
        if w not in warnings:
            warnings.append(w)

    # Late import avoids control.acceptance ↔ verify.runners cycle
    from uloop.control.acceptance import acceptance_totals, evaluate_goal_criteria

    # Goal criteria evaluation (prefer structured criteria)
    criteria = list(goal_criteria or [])
    if not criteria and acceptance:
        # Legacy string acceptance: file: paths + manual warnings
        for criterion in acceptance:
            if str(criterion).lower().startswith("file:"):
                rel = str(criterion).split(":", 1)[1].strip()
                criteria.append(
                    GoalCriterion(
                        description=str(criterion),
                        verifier="path_affected",
                        required=True,
                        details={"path": rel},
                        passed=(worktree / rel).exists(),
                    )
                )
            else:
                warnings.append(f"acceptance_manual:{criterion}")
                criteria.append(
                    GoalCriterion(
                        description=str(criterion),
                        verifier="host_evidence",
                        required=False,
                        passed=None,
                    )
                )

    tool_ok = ok and "implementation_unchanged" not in failures
    evaluated = evaluate_goal_criteria(
        criteria,
        changed_files=list(checks["implementation"].get("changed_files") or []),
        checks=checks,
        verification_ok=tool_ok,
        host_executed=host_executed,
        anti_cheat_violations=anti,
    )

    totals = acceptance_totals(evaluated)
    checks["acceptance"] = {
        **totals,
        "criteria": [c.model_dump() for c in evaluated],
    }
    checks["goal_criteria"] = checks["acceptance"]["criteria"]
    # Goal criteria are tracked separately — do not fold into tool-level ok
    # (avoids circular verification↔goal failure). Engine uses required_goal_*.

    (evidence_dir / "verification.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    paths.append(str(evidence_dir / "verification.json"))
    (evidence_dir / "implementation.json").write_text(
        json.dumps(checks["implementation"], indent=2), encoding="utf-8"
    )
    paths.append(str(evidence_dir / "implementation.json"))

    return VerificationResult(
        ok=tool_ok,
        checks=checks,
        failures=failures,
        warnings=warnings,
        anti_cheat_violations=anti,
        evidence_paths=paths,
    )
