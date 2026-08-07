"""Deterministic progress measurement."""

from __future__ import annotations

from typing import Any

from uloop.models import ProgressSnapshot, VerificationResult


def score_progress(
    verification: VerificationResult,
    diff_meta: dict[str, Any] | None = None,
    *,
    coding_goal: bool = False,
    host_executed: bool = True,
    implementation_changed: bool | None = None,
) -> ProgressSnapshot:
    diff_meta = diff_meta or {}
    checks = verification.checks or {}
    acc = checks.get("acceptance") or {}
    pytest_info = checks.get("pytest") or {}
    sec = checks.get("security") or {}
    impl = checks.get("implementation") or {}

    tests_failed = 1 if pytest_info.get("exit", 0) not in (0, None) and "pytest" in checks else 0
    tests_passed = 1 if pytest_info.get("exit") == 0 else 0

    security_findings = 0
    for _name, block in (sec.items() if isinstance(sec, dict) else []):
        if isinstance(block, dict) and isinstance(block.get("findings"), int) and block["findings"] > 0:
            security_findings += block["findings"]

    acc_pass = int(acc.get("passed") or 0)
    acc_fail = int(acc.get("failed") or 0)
    acc_pending = int(acc.get("pending") or 0)
    acc_total = int(acc.get("total") or (acc_pass + acc_fail + acc_pending))
    # Invariant
    if acc_total and acc_pass + acc_fail + acc_pending != acc_total:
        acc_pending = max(0, acc_total - acc_pass - acc_fail)

    changed_files = int(
        diff_meta.get("changed_file_count")
        or impl.get("changed_file_count")
        or (checks.get("git") or {}).get("changed_file_count")
        or 0
    )
    changed_lines = int(
        diff_meta.get("changed_lines")
        or impl.get("changed_lines")
        or (checks.get("git") or {}).get("changed_lines")
        or 0
    )

    if implementation_changed is None:
        implementation_changed = bool(impl.get("implementation_changed"))

    # Factors: goal acceptance 50%, required verification 25%,
    # implementation evidence 15%, security/anti-cheat 10%
    score = 0.0
    if acc_total:
        score += 0.5 * (acc_pass / acc_total)
    elif host_executed:
        score += 0.0

    # Required verification portion
    required_blocks = []
    for key, block in checks.items():
        if key in ("stack", "git", "implementation", "acceptance", "goal_criteria"):
            continue
        if isinstance(block, dict) and block.get("required") and block.get("available"):
            required_blocks.append(block)
        if key == "security" and isinstance(block, dict):
            for sub in block.values():
                if isinstance(sub, dict) and sub.get("required") and sub.get("available"):
                    required_blocks.append(sub)
    if required_blocks:
        passed_req = sum(1 for b in required_blocks if b.get("passed") is True)
        score += 0.25 * (passed_req / len(required_blocks))
    elif verification.ok:
        score += 0.25

    if implementation_changed:
        score += 0.15
    if not verification.anti_cheat_violations and security_findings == 0:
        score += 0.10

    # Caps / ceilings
    if coding_goal and not implementation_changed:
        score = min(score, 0.25)

    cannot_perfect = (
        (coding_goal and not implementation_changed)
        or (not verification.ok)
        or (acc_pending > 0)
        or (not host_executed)
        or (acc_fail > 0)
    )
    if cannot_perfect:
        score = min(score, 0.99)

    return ProgressSnapshot(
        acceptance_passed=acc_pass,
        acceptance_failed=acc_fail,
        acceptance_pending=acc_pending,
        acceptance_total=acc_total,
        tests_passed=tests_passed,
        tests_failed=tests_failed,
        build_ok=bool(verification.ok),
        security_findings=security_findings,
        a11y_findings=int((checks.get("a11y") or {}).get("findings") or 0),
        design_findings=int((checks.get("design") or {}).get("findings") or 0),
        changed_files=changed_files,
        changed_lines=changed_lines,
        unexplained_scope_growth=changed_files > 40,
        repeated_errors=len(verification.failures),
        score=max(0.0, min(1.0, score)),
        implementation_changed=bool(implementation_changed),
    )


def measurable_improvement(prev: ProgressSnapshot, cur: ProgressSnapshot) -> bool:
    if cur.score > prev.score + 0.01:
        return True
    if cur.acceptance_failed < prev.acceptance_failed:
        return True
    if cur.tests_failed < prev.tests_failed:
        return True
    if cur.security_findings < prev.security_findings:
        return True
    if cur.acceptance_passed > prev.acceptance_passed:
        return True
    return bool(cur.implementation_changed and not prev.implementation_changed)


def no_progress_streak(history: list[ProgressSnapshot], streak: int = 2) -> bool:
    if len(history) < streak + 1:
        return False
    recent = history[-(streak + 1) :]
    for i in range(1, len(recent)):
        if measurable_improvement(recent[i - 1], recent[i]):
            return False
    return True
