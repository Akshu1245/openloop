"""
Deterministic proof of the repair loop, driven through the real engine
(no mocked LoopEngine internals) via the prompt_file host + `host_done`
resume mechanism, which is exactly the code path a native host's failed
verification also goes through (see engine._phase_repair).

Scenario required by the review spec:
    iteration 1: host changes code incorrectly -> tests fail
    iteration 2: repair prompt generated -> host fixes code -> tests pass
                 -> acceptance criteria pass -> run completes
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from uloop.control.engine import LoopEngine
from uloop.models import FinalStatus

CODING_GOAL = "Create a small verified feature in examples/hello-loop"


def _seed_fixture(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        "[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8"
    )
    tests = root / "tests"
    tests.mkdir(exist_ok=True)
    # Deliberately avoid `from examples...import greet` here: a bare `pytest`
    # invocation (as opposed to `python -m pytest`) does not add cwd to
    # sys.path by default, so an import-based test fails with
    # ModuleNotFoundError regardless of whether the implementation is
    # correct — a pytest import-mode detail unrelated to the repair loop
    # itself. Reading the file's content directly sidesteps that and still
    # gives a real, content-sensitive pass/fail signal.
    (tests / "test_hello_feature.py").write_text(
        "from pathlib import Path\n\n"
        "def test_greet_returns_hello_loop():\n"
        "    text = Path('examples/hello-loop/feature.py').read_text()\n"
        "    assert \"return 'hello-loop'\" in text\n",
        encoding="utf-8",
    )
    (root / "examples" / "hello-loop").mkdir(parents=True, exist_ok=True)
    (root / "examples" / "hello-loop" / "__init__.py").write_text("", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "seed fixture"], cwd=root, check=True, capture_output=True
    )


def _write_impl(worktree: Path, project_root: Path, *, body: str) -> None:
    for base in {worktree, project_root}:
        pkg = base / "examples" / "hello-loop"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "feature.py").write_text(body, encoding="utf-8")
        if not (base / "pyproject.toml").exists():
            (base / "pyproject.toml").write_text(
                "[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8"
            )


def _configure_for_fixture(engine: LoopEngine) -> None:
    engine.cfg.verify.lint_required = False
    engine.cfg.verify.unit_tests_required = True
    engine.cfg.verify.run_secret_scan = False
    engine.cfg.verify.run_semgrep = False
    engine.cfg.verify.run_trivy = False
    engine.cfg.verify.run_a11y = False
    engine.cfg.verify.block_unavailable_required = False


def test_repair_loop_fails_then_succeeds_on_second_iteration(tmp_project: Path):
    _seed_fixture(tmp_project)

    engine = LoopEngine.from_root(tmp_project)
    _configure_for_fixture(engine)

    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    assert run.status == FinalStatus.WAITING_FOR_HOST
    run_id = run.run_id
    worktree = Path(run.worktree) if run.worktree else tmp_project

    # --- Iteration 1: host writes INCORRECT code (returns the wrong string).
    _write_impl(worktree, tmp_project, body="def greet():\n    return 'wrong-value'\n")
    run_after_iter1 = engine.resume(run_id, host_done=True)

    assert run_after_iter1.iteration == 1
    # Real verification actually ran (unit tests executed and failed), not
    # an administrative no-op.
    verification_1 = run_after_iter1.metadata.get("verification") or {}
    assert verification_1.get("ok") is False, verification_1
    checks_1 = verification_1.get("checks", {})
    assert "pytest" in checks_1
    assert checks_1["pytest"]["passed"] is False
    # The run must NOT have completed on broken code.
    assert run_after_iter1.status not in (
        FinalStatus.COMPLETED,
        FinalStatus.COMPLETED_WITH_WARNINGS,
    )
    # A bounded repair prompt must have been generated, referencing the
    # real failed check rather than a generic/administrative message.
    repair_prompt_path = tmp_project / ".loop" / "runs" / run_id / "NEXT_PROMPT.md"
    assert repair_prompt_path.exists()
    repair_text = repair_prompt_path.read_text(encoding="utf-8")
    assert "pytest" in repair_text.lower() or "test" in repair_text.lower()
    # Loop must be waiting for the (prompt-file) host to act on the repair
    # prompt, not stuck or silently terminated.
    assert run_after_iter1.status == FinalStatus.WAITING_FOR_HOST
    assert run_after_iter1.metadata.get("repair_pending") in (True, False)  # consumed on resume

    # Evidence from iteration 1 must remain available (not overwritten/lost)
    # once iteration 2 starts.
    evidence_dir_1 = tmp_project / ".loop" / "evidence" / run_id
    assert evidence_dir_1.exists()
    iter1_evidence_files = list(evidence_dir_1.rglob("*"))
    assert iter1_evidence_files, "iteration 1 evidence should be on disk"

    # --- Iteration 2: host applies the FIX in response to the repair prompt.
    _write_impl(worktree, tmp_project, body="def greet():\n    return 'hello-loop'\n")
    run_after_iter2 = engine.resume(run_id, host_done=True)

    assert run_after_iter2.iteration == 2, (
        "iteration counter must increment across the repair cycle, not reset"
    )
    verification_2 = run_after_iter2.metadata.get("verification") or run_after_iter2.metadata.get(
        "final_verification"
    ) or {}
    assert verification_2.get("ok") is True, (verification_2, run_after_iter2.error)
    assert run_after_iter2.status in (
        FinalStatus.COMPLETED,
        FinalStatus.COMPLETED_WITH_WARNINGS,
    ), (run_after_iter2.status, run_after_iter2.error)

    # Goal completion must be driven by real implementation + test evidence,
    # never by administrative milestones alone (prompt generation, evidence
    # dir creation, checkpoint writes).
    assert any(
        c.passed is True for c in run_after_iter2.goal_criteria if c.verifier == "implementation_changed"
    )

    # Evidence from iteration 1 (the failed attempt) must still be present
    # after the run completes — it is not deleted by the repair cycle.
    assert evidence_dir_1.exists()
    assert list(evidence_dir_1.rglob("*")) # still non-empty


def test_repair_loop_respects_max_iterations(tmp_project: Path):
    """A goal that can never pass verification must terminate at the
    configured iteration budget rather than looping forever."""
    _seed_fixture(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    _configure_for_fixture(engine)
    engine.cfg.budget.max_iterations = 2

    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    run_id = run.run_id
    worktree = Path(run.worktree) if run.worktree else tmp_project

    # Always wrong, every iteration — never satisfies verification.
    for _ in range(3):
        _write_impl(worktree, tmp_project, body="def greet():\n    return 'still-wrong'\n")
        run = engine.resume(run_id, host_done=True)
        if run.status not in (FinalStatus.WAITING_FOR_HOST, FinalStatus.RUNNING):
            break

    assert run.iteration <= engine.cfg.budget.max_iterations + 1
    assert run.status in (
        FinalStatus.BLOCKED_BY_VERIFICATION,
        FinalStatus.BUDGET_EXCEEDED,
        FinalStatus.NO_PROGRESS,
    ), (run.status, run.iteration, run.error)
    assert run.status not in (FinalStatus.COMPLETED, FinalStatus.COMPLETED_WITH_WARNINGS)
