"""Regression tests for goal vs system acceptance and completion lifecycle."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from typer.testing import CliRunner

from uloop.cli import EXIT, app
from uloop.config import VerifyConfig
from uloop.control.acceptance import (
    acceptance_totals,
    default_goal_criteria,
    is_coding_goal,
)
from uloop.control.engine import LoopEngine
from uloop.control.progress import score_progress
from uloop.models import FinalStatus, GoalCriterion, Phase, VerificationResult
from uloop.verify.implementation import classify_changed_files
from uloop.verify.runners import aggregate_ok, run_verification

runner = CliRunner()

CODING_GOAL = "Create a small verified feature in examples/hello-loop"


def _init(engine_root: Path) -> None:
    runner.invoke(app, ["init", "--path", str(engine_root)])


def test_01_prompt_file_no_wait_waiting_for_host(tmp_project: Path):
    _init(tmp_project)
    r = runner.invoke(
        app,
        [
            "start",
            "--path",
            str(tmp_project),
            "--host",
            "prompt_file",
            "--goal",
            CODING_GOAL,
            "--no-wait",
        ],
    )
    assert r.exit_code == 0
    engine = LoopEngine.from_root(tmp_project)
    run = engine.store.list_runs(1)[0]
    assert run.status == FinalStatus.WAITING_FOR_HOST
    assert run.phase == Phase.BOUNDED_EXECUTION
    assert run.metadata.get("prompt_path")
    assert (tmp_project / ".loop" / "runs" / run.run_id / "NEXT_PROMPT.md").exists()
    assert run.status != FinalStatus.COMPLETED_WITH_WARNINGS


def test_02_cannot_complete_before_host_done(tmp_project: Path):
    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    assert run.status == FinalStatus.WAITING_FOR_HOST
    # resume without host-done must not enter completed states
    run2 = engine.resume(run.run_id, host_done=False)
    assert run2.status == FinalStatus.WAITING_FOR_HOST
    assert run2.status not in (FinalStatus.COMPLETED, FinalStatus.COMPLETED_WITH_WARNINGS)


def test_03_no_non_loop_changes_blocks_coding_completion(tmp_project: Path):
    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    # Only administrative change
    prompt = tmp_project / ".loop" / "runs" / run.run_id / "NEXT_PROMPT.md"
    prompt.write_text(prompt.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
    run2 = engine.resume(run.run_id, host_done=True)
    assert run2.status in (FinalStatus.NO_PROGRESS, FinalStatus.BLOCKED_BY_VERIFICATION)
    assert run2.status not in (FinalStatus.COMPLETED, FinalStatus.COMPLETED_WITH_WARNINGS)
    impl = run2.metadata.get("implementation") or {}
    assert impl.get("implementation_changed") is False


def test_04_next_prompt_not_implementation():
    classified = classify_changed_files(
        [".loop/runs/run_abc/NEXT_PROMPT.md", ".loop/STATE.md", ".design-intelligence/x.md"]
    )
    assert classified["implementation_changed"] is False
    assert classified["implementation_files"] == []
    assert classified["administrative_files"]


def test_05_required_ruff_failure_ok_false(tmp_project: Path):
    (tmp_project / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n", encoding="utf-8")
    cfg = VerifyConfig(run_lint=True, lint_required=True, run_unit_tests=False, run_typecheck=False, run_a11y=False, anti_cheat=False, run_secret_scan=False, run_semgrep=False, run_trivy=False)
    evidence = tmp_project / ".loop" / "evidence" / "ruff_req"
    with (
        mock.patch("uloop.verify.runners._which", side_effect=lambda n: "ruff" if n == "ruff" else None),
        mock.patch("uloop.verify.runners._run", return_value=(1, "error")),
    ):
        result = run_verification(tmp_project, evidence, cfg, host_executed=True, coding_goal=False)
    assert result.checks["ruff"]["required"] is True
    assert result.checks["ruff"]["passed"] is False
    assert result.ok is False


def test_06_optional_ruff_failure_warning_may_ok(tmp_project: Path):
    (tmp_project / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n", encoding="utf-8")
    cfg = VerifyConfig(
        run_lint=True,
        lint_required=False,
        run_unit_tests=False,
        run_typecheck=False,
        run_a11y=False,
        anti_cheat=True,
        anti_cheat_required=True,
        run_secret_scan=False,
        run_semgrep=False,
        run_trivy=False,
    )
    evidence = tmp_project / ".loop" / "evidence" / "ruff_opt"
    with (
        mock.patch("uloop.verify.runners._which", side_effect=lambda n: "ruff" if n == "ruff" else None),
        mock.patch("uloop.verify.runners._run", return_value=(1, "error")),
        mock.patch("uloop.verify.runners.scan_evidence_file", return_value=[]),
    ):
        result = run_verification(tmp_project, evidence, cfg, host_executed=True, coding_goal=False)
    assert result.checks["ruff"]["required"] is False
    assert result.checks["ruff"]["passed"] is False
    assert any("ruff" in w for w in result.warnings)
    # optional failure must not force ok=false by itself
    ok, _fail, _warn = aggregate_ok(result.checks, block_unavailable_required=False)
    assert ok is True


def test_07_acceptance_totals_consistent():
    criteria = [
        GoalCriterion(description="a", verifier="implementation_changed", passed=True),
        GoalCriterion(description="b", verifier="tests", passed=False),
        GoalCriterion(description="c", verifier="verification", passed=None),
    ]
    totals = acceptance_totals(criteria)
    assert totals["passed"] + totals["failed"] + totals["pending"] == totals["total"]
    assert totals == {"passed": 1, "failed": 1, "pending": 1, "total": 3}
    # Must not look like 1/1
    assert not (totals["passed"] == 1 and totals["total"] == 1)


def test_08_progress_score_capped_without_implementation():
    v = VerificationResult(
        ok=True,
        checks={
            "acceptance": {"passed": 3, "failed": 0, "pending": 0, "total": 3},
            "implementation": {"implementation_changed": False},
            "anti_cheat": {"required": True, "available": True, "passed": True},
        },
        anti_cheat_violations=[],
    )
    snap = score_progress(v, coding_goal=True, host_executed=True, implementation_changed=False)
    assert snap.score <= 0.25
    assert snap.score < 1.0


def test_09_completed_with_warnings_requires_mandatory_goal_criteria(tmp_project: Path):
    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    # Force a path that would previously soft-complete with only system milestones
    assert run.goal_criteria
    assert all(c.passed is None for c in run.goal_criteria)
    assert run.status != FinalStatus.COMPLETED_WITH_WARNINGS
    # System criteria may pass while goal criteria pending
    assert run.system_criteria
    # completed_with_warnings still requires mandatory goal criteria — cannot reach it yet
    run2 = engine.resume(run.run_id, host_done=True)
    if run2.status == FinalStatus.COMPLETED_WITH_WARNINGS:
        assert all(c.passed is True for c in run2.goal_criteria if c.required)
    else:
        assert run2.status in (
            FinalStatus.NO_PROGRESS,
            FinalStatus.BLOCKED_BY_VERIFICATION,
            FinalStatus.WAITING_FOR_HOST,
        )


def test_10_resume_after_host_done_reaches_verification(tmp_project: Path):
    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start("Inspect repository structure", host="prompt_file", wait_for_host=False)
    assert run.status == FinalStatus.WAITING_FOR_HOST
    run2 = engine.resume(run.run_id, host_done=True)
    assert run2.metadata.get("host_executed") is True
    assert run2.metadata.get("verification") or run2.metadata.get("final_verification")
    assert run2.status != FinalStatus.WAITING_FOR_HOST or run2.metadata.get("verification")


def test_11_successful_fixture_feature_completed(tmp_project: Path):
    _init(tmp_project)
    # Seed hello-loop feature + test before host-done so evidence sees changes
    feature_dir = tmp_project / "examples" / "hello-loop"
    feature_dir.mkdir(parents=True)
    (feature_dir / "feature.py").write_text("def greet():\n    return 'hello-loop'\n", encoding="utf-8")
    tests = tmp_project / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_hello_feature.py").write_text(
        "from examples.hello_loop_feature import greet\n"
        if False
        else "def test_greet_file_exists():\n    from pathlib import Path\n"
        "    assert (Path('examples') / 'hello-loop' / 'feature.py').exists()\n",
        encoding="utf-8",
    )
    (tmp_project / "pyproject.toml").write_text(
        "[project]\nname='demo'\nversion='0.0.1'\n",
        encoding="utf-8",
    )
    import subprocess

    subprocess.run(["git", "add", "-A"], cwd=tmp_project, check=True, capture_output=True)
    # Leave changes unstaged? collect_diff uses status --porcelain which sees untracked+modified.
    # After add they're staged — status still shows them. Good.
    # Actually after add, porcelain shows staged. Fine.

    engine = LoopEngine.from_root(tmp_project)
    # Soften verify for fixture: optional lint, don't require missing security tools
    engine.cfg.verify.lint_required = False
    engine.cfg.verify.unit_tests_required = True
    engine.cfg.verify.run_secret_scan = False
    engine.cfg.verify.run_semgrep = False
    engine.cfg.verify.run_trivy = False
    engine.cfg.verify.run_a11y = False
    engine.cfg.verify.block_unavailable_required = False

    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    assert run.status == FinalStatus.WAITING_FOR_HOST

    # Ensure changes visible in worktree as well
    wt = Path(run.worktree) if run.worktree else tmp_project
    if wt != tmp_project:
        (wt / "examples" / "hello-loop").mkdir(parents=True, exist_ok=True)
        (wt / "examples" / "hello-loop" / "feature.py").write_text(
            "def greet():\n    return 'hello-loop'\n", encoding="utf-8"
        )
        (wt / "tests").mkdir(exist_ok=True)
        (wt / "tests" / "test_hello_feature.py").write_text(
            "from pathlib import Path\n\ndef test_greet_file_exists():\n"
            "    assert (Path('examples') / 'hello-loop' / 'feature.py').exists()\n",
            encoding="utf-8",
        )
        if not (wt / "pyproject.toml").exists():
            (wt / "pyproject.toml").write_text(
                "[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8"
            )

    run2 = engine.resume(run.run_id, host_done=True)
    assert run2.status in (FinalStatus.COMPLETED, FinalStatus.COMPLETED_WITH_WARNINGS), (
        run2.status,
        run2.error,
        run2.metadata.get("verification"),
    )
    assert any(c.passed is True for c in run2.goal_criteria if c.verifier == "implementation_changed")


def test_12_host_done_no_changes_no_progress(tmp_project: Path):
    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    run2 = engine.resume(run.run_id, host_done=True)
    assert run2.status in (FinalStatus.NO_PROGRESS, FinalStatus.BLOCKED_BY_VERIFICATION)


def test_coding_goal_detection():
    assert is_coding_goal(CODING_GOAL)
    assert not is_coding_goal("Summarize this repository")


def test_default_coding_criteria_cover_hello_loop():
    crit = default_goal_criteria(CODING_GOAL)
    verifiers = {c.verifier for c in crit}
    assert "implementation_changed" in verifiers
    assert "path_affected" in verifiers
    assert "verification" in verifiers
    assert any("examples/hello-loop" in c.description for c in crit)


def test_exit_map_waiting_for_host():
    assert EXIT[FinalStatus.WAITING_FOR_HOST] == 0


def test_report_separates_goal_and_loop(tmp_project: Path):
    from uloop.control.reporting import write_report

    _init(tmp_project)
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start(CODING_GOAL, host="prompt_file", wait_for_host=False)
    path = write_report(tmp_project, run)
    text = path.read_text(encoding="utf-8")
    assert "## Goal completion" in text
    assert "## Loop execution" in text
    assert "never sufficient for goal completion" in text.lower() or "not proof of goal completion" in text.lower()
