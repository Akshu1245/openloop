"""Goal vs system acceptance criteria generation and evaluation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from uloop.models import GoalCriterion, SystemCriterion
from uloop.verify.implementation import (
    classify_changed_files,
    normalize_repo_path,
    path_affected,
)

_CODING_VERBS = (
    "create",
    "implement",
    "feature",
    "fix",
    "add",
    "build",
    "write",
    "refactor",
    "update",
    "introduce",
)
_PATH_RE = re.compile(
    r"(?P<path>(?:examples|src|tests|app|lib|packages|backend|frontend)/[\w./\-]+)",
    re.IGNORECASE,
)
_TEST_HINTS = ("test", "tests/", "pytest", "verify", "verification", "spec")


def extract_target_paths(goal: str) -> list[str]:
    found = [normalize_repo_path(m.group("path")) for m in _PATH_RE.finditer(goal or "")]
    # de-dupe preserve order
    out: list[str] = []
    for p in found:
        if p and p not in out:
            out.append(p.rstrip("/"))
    return out


def is_coding_goal(goal: str) -> bool:
    g = (goal or "").lower()
    has_verb = any(v in g for v in _CODING_VERBS)
    has_path = bool(extract_target_paths(goal))
    # Explicit coding phrasing even without path
    if has_verb and any(k in g for k in ("feature", "bug", "fix", "implement", "create", "add")):
        return True
    return has_verb and has_path


def default_system_criteria(run_id: str) -> list[SystemCriterion]:
    return [
        SystemCriterion(
            description=f"Prompt package generated (.loop/runs/{run_id}/NEXT_PROMPT.md)",
            required=True,
            passed=None,
        ),
        SystemCriterion(
            description="Run checkpoint persisted in loop state store",
            required=True,
            passed=None,
        ),
        SystemCriterion(
            description=f"Evidence directory allocated under .loop/evidence/{run_id}",
            required=True,
            passed=None,
        ),
    ]


def default_goal_criteria(goal: str, *, coding: bool | None = None) -> list[GoalCriterion]:
    coding = is_coding_goal(goal) if coding is None else coding
    targets = extract_target_paths(goal)
    if not coding:
        return [
            GoalCriterion(
                description="Goal-specific deliverable produced or verified by host evidence",
                verifier="host_evidence",
                required=True,
            ),
            GoalCriterion(
                description="Required project verification checks pass",
                verifier="verification",
                required=True,
            ),
            GoalCriterion(
                description="No required anti-cheat/security blockers",
                verifier="anti_cheat",
                required=True,
            ),
        ]

    criteria = [
        GoalCriterion(
            description="Repository implementation changed (non-administrative files)",
            verifier="implementation_changed",
            required=True,
        ),
        GoalCriterion(
            description="At least one non-.loop file changed",
            verifier="non_loop_changed",
            required=True,
        ),
    ]
    if targets:
        for t in targets:
            criteria.append(
                GoalCriterion(
                    description=f"Requested target path affected: {t}",
                    verifier="path_affected",
                    required=True,
                    details={"path": t},
                )
            )
    else:
        criteria.append(
            GoalCriterion(
                description="At least one meaningful source/content change exists",
                verifier="implementation_changed",
                required=True,
            )
        )

    wants_tests = any(h in goal.lower() for h in _TEST_HINTS) or coding
    if wants_tests:
        criteria.append(
            GoalCriterion(
                description="A test or deterministic verification demonstrates the feature",
                verifier="tests",
                required=True,
            )
        )

    criteria.extend(
        [
            GoalCriterion(
                description="All required project verification checks pass",
                verifier="verification",
                required=True,
            ),
            GoalCriterion(
                description="No required anti-cheat/security blockers",
                verifier="anti_cheat",
                required=True,
            ),
        ]
    )
    return criteria


def sync_acceptance_strings(goal_criteria: list[GoalCriterion]) -> list[str]:
    return [c.description for c in goal_criteria]


def acceptance_totals(goal_criteria: list[GoalCriterion]) -> dict[str, int]:
    passed = sum(1 for c in goal_criteria if c.passed is True)
    failed = sum(1 for c in goal_criteria if c.passed is False)
    pending = sum(1 for c in goal_criteria if c.passed is None)
    total = len(goal_criteria)
    assert passed + failed + pending == total
    return {"passed": passed, "failed": failed, "pending": pending, "total": total}


def evaluate_system_criteria(
    criteria: list[SystemCriterion],
    *,
    project_root: Path,
    run_id: str,
    checkpointed: bool = True,
) -> list[SystemCriterion]:
    prompt = project_root / ".loop" / "runs" / run_id / "NEXT_PROMPT.md"
    evidence = project_root / ".loop" / "evidence" / run_id
    out: list[SystemCriterion] = []
    for c in criteria:
        cc = c.model_copy(deep=True)
        desc = cc.description.lower()
        if "prompt" in desc or "next_prompt" in desc:
            cc.passed = prompt.exists()
        elif "checkpoint" in desc or "persisted" in desc:
            cc.passed = bool(checkpointed)
        elif "evidence" in desc:
            evidence.mkdir(parents=True, exist_ok=True)
            cc.passed = evidence.exists()
        else:
            cc.passed = True
        out.append(cc)
    return out


def _has_test_evidence(implementation_files: list[str], checks: dict[str, Any]) -> bool:
    for f in implementation_files:
        nf = normalize_repo_path(f).lower()
        name = Path(nf).name
        if (
            "/tests/" in f"/{nf}/"
            or nf.startswith("tests/")
            or name.startswith("test_")
            or name.endswith(("_test.py", ".test.ts", ".spec.ts", "_test.go"))
        ):
            return True
    pytest_info = checks.get("pytest") or {}
    npm = checks.get("npm_test") or {}
    return bool(
        (pytest_info.get("available") and pytest_info.get("executed") and pytest_info.get("passed") is True)
        or (npm.get("available") and npm.get("executed") and npm.get("passed") is True)
    )


def evaluate_goal_criteria(
    criteria: list[GoalCriterion],
    *,
    changed_files: list[str] | None,
    checks: dict[str, Any] | None,
    verification_ok: bool | None,
    host_executed: bool,
    anti_cheat_violations: list[str] | None = None,
) -> list[GoalCriterion]:
    """Evaluate goal criteria. Pending until host has executed."""
    checks = checks or {}
    classified = classify_changed_files(changed_files)
    impl_files = list(classified.get("implementation_files") or [])
    impl_changed = bool(classified.get("implementation_changed"))
    anti = anti_cheat_violations or list((checks.get("anti_cheat") or {}).get("violations") or [])

    out: list[GoalCriterion] = []
    for c in criteria:
        cc = c.model_copy(deep=True)
        if not host_executed:
            cc.passed = None
            out.append(cc)
            continue

        v = cc.verifier
        if v == "implementation_changed":
            cc.passed = impl_changed
        elif v == "non_loop_changed":
            cc.passed = impl_changed  # admin filter already excludes .loop
        elif v == "path_affected":
            target = str((cc.details or {}).get("path") or "")
            cc.passed = path_affected(impl_files, target) if target else impl_changed
        elif v == "tests":
            cc.passed = _has_test_evidence(impl_files, checks)
        elif v == "verification":
            if verification_ok is None:
                cc.passed = None
            else:
                cc.passed = bool(verification_ok)
        elif v == "anti_cheat":
            cc.passed = len(anti) == 0
        elif v == "host_evidence":
            # Non-coding: require some host claim or any changed file / verification
            cc.passed = bool(impl_changed or verification_ok)
        else:
            cc.passed = None
        out.append(cc)
    return out


def required_goal_passed(criteria: list[GoalCriterion]) -> bool:
    req = [c for c in criteria if c.required]
    return bool(req) and all(c.passed is True for c in req)


def required_goal_pending(criteria: list[GoalCriterion]) -> bool:
    return any(c.required and c.passed is None for c in criteria)


def required_goal_failed(criteria: list[GoalCriterion]) -> bool:
    return any(c.required and c.passed is False for c in criteria)
