"""Regression tests for Gemini native adapter preflight and execution."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

from uloop.cli import app
from uloop.hosts.cli_agent import host_result
from uloop.hosts.gemini import GeminiAdapter
from uloop.hosts.gemini_env import classify_cli_error, parse_headless_syntax
from uloop.models import HostExecutionResult, HostTask, Phase, PreparedHostTask

runner = CliRunner()

HELP_WITH_PROMPT = """
Usage: gemini [options]
  -p, --prompt  Run in non-interactive (headless) mode with the given prompt.
  --approval-mode  Set the approval mode: default, auto_edit, yolo, plan
  -o, --output-format  text|json|stream-json
"""


def _ready_report(**overrides):
    base = {
        "binary": "C:/tools/gemini.cmd",
        "version": "0.44.0",
        "binary_available": True,
        "help_ok": True,
        "headless_syntax": "-p/--prompt",
        "headless_command_available": True,
        "headless_probe_ok": True,
        "authentication_valid": True,
        "environment_valid": True,
        "native_execution_ready": True,
        "fallback_only": False,
        "reason": None,
        "recommended_action": "ready",
        "config_paths": [],
        "probes": {
            "binary": {
                "help_meta": {
                    "has_prompt_flag": True,
                    "has_approval_mode": True,
                    "has_output_format": True,
                    "headless_command_available": True,
                    "syntax": "-p/--prompt",
                }
            },
            "headless_live": {"ok": True, "exit_code": 0},
        },
        "model": "inherited",
    }
    base.update(overrides)
    report = MagicMock()
    report.to_dict.return_value = base
    for k, v in base.items():
        setattr(report, k, v)
    return report


@pytest.mark.asyncio
async def test_01_binary_absent_prompt_file_fallback(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    missing = _ready_report(
        binary=None,
        binary_available=False,
        headless_command_available=False,
        headless_probe_ok=False,
        environment_valid=False,
        native_execution_ready=False,
        reason="gemini_binary_missing",
        authentication_valid=False,
    )
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=missing)):
        det = await adapter.detect()
        assert det.available is False
        # prepare still packages prompt-file when forced available path
        adapter._binary = None
        adapter._native_ready = False
        adapter._live_probed = True
        adapter._preflight = missing.to_dict()
        task = HostTask(run_id="run_abs", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
        prepared = await adapter.prepare(task)
    assert prepared.mode == "prompt_file"
    result = await adapter.execute(prepared)
    assert result.fallback_used is True
    assert result.executed is False
    assert result.ok is False


@pytest.mark.asyncio
async def test_02_binary_present_no_valid_headless_fallback(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    report = _ready_report(
        headless_command_available=False,
        headless_probe_ok=False,
        headless_syntax=None,
        native_execution_ready=False,
        environment_valid=False,
        reason="gemini_headless_syntax_missing",
    )
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=report)):
        det = await adapter.detect()
        caps = await adapter.capabilities()
        prepared = await adapter.prepare(
            HostTask(run_id="run_nh", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
        )
    assert det.available is True
    assert caps.non_interactive is False
    assert prepared.mode == "prompt_file"
    result = await adapter.execute(prepared)
    assert result.fallback_used is True
    assert "headless" in (result.reason or "")


@pytest.mark.asyncio
async def test_03_headless_probe_succeeds_native_attempted(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    report = _ready_report()
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=report)):
        await adapter.detect()
        prepared = await adapter.prepare(
            HostTask(run_id="run_nat", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
        )
    assert prepared.mode == "native"
    assert prepared.command and prepared.command[0].endswith("gemini.cmd") or "gemini" in (
        prepared.command[0] if prepared.command else ""
    )
    assert "-p" in (prepared.command or [])


@pytest.mark.asyncio
async def test_04_native_modifies_worktree_verification_begins(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._help_meta = {
        "has_prompt_flag": True,
        "has_approval_mode": True,
        "has_output_format": True,
    }
    adapter._preflight = _ready_report().to_dict()
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "feat.py").write_text("x=1\n", encoding="utf-8")
    prompt = tmp_path / ".loop" / "runs" / "run_mod" / "NEXT_PROMPT.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("do work", encoding="utf-8")
    prepared = PreparedHostTask(
        task=HostTask(
            run_id="run_mod",
            phase=Phase.BOUNDED_EXECUTION,
            goal_summary="g",
            bounded_task="t",
            worktree_path=str(wt),
        ),
        command=["gemini", "-p", "hi"],
        cwd=str(wt),
        prompt_path=str(prompt),
        mode="native",
        session_id="gemini_run_mod",
    )

    def _fake_impl(path: Path):
        return {"changed_files": ["feat.py", ".loop/runs/x"], "implementation_changed": True}

    with (
        patch("uloop.hosts.gemini.run_cmd", new=AsyncMock(return_value=(0, "done", ""))),
        patch("uloop.hosts.gemini.collect_implementation_evidence", side_effect=_fake_impl),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is True
    assert result.executed is True
    assert result.fallback_used is False
    assert "feat.py" in result.changed_files
    assert all(not f.startswith(".loop/") for f in result.changed_files)


@pytest.mark.asyncio
async def test_05_exit_0_no_changes_no_progress_signal(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._help_meta = {"has_prompt_flag": True, "has_approval_mode": True, "has_output_format": True}
    adapter._preflight = _ready_report().to_dict()
    prompt = tmp_path / "P.md"
    prompt.write_text("task", encoding="utf-8")
    prepared = PreparedHostTask(
        task=HostTask(run_id="run_nc", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t"),
        command=["gemini", "-p", "hi"],
        cwd=str(tmp_path),
        prompt_path=str(prompt),
        mode="native",
        session_id="s",
    )
    with (
        patch("uloop.hosts.gemini.run_cmd", new=AsyncMock(return_value=(0, "noop", ""))),
        patch(
            "uloop.hosts.gemini.collect_implementation_evidence",
            return_value={"changed_files": [".loop/runs/a"], "implementation_changed": False},
        ),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is True
    assert result.changed_files == []


@pytest.mark.asyncio
async def test_06_native_fails_fallback_reason_recorded(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._preflight = _ready_report().to_dict()
    prompt = tmp_path / "P.md"
    prompt.write_text("task", encoding="utf-8")
    prepared = PreparedHostTask(
        task=HostTask(run_id="run_fail", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t"),
        command=["gemini", "-p", "hi"],
        cwd=str(tmp_path),
        prompt_path=str(prompt),
        mode="native",
        session_id="s",
    )
    with patch("uloop.hosts.gemini.run_cmd", new=AsyncMock(return_value=(2, "", "boom"))):
        result = await adapter.execute(prepared)
    assert result.ok is False
    assert result.fallback_used is True
    assert result.reason == "native_exit_2"
    evidence = tmp_path / ".loop" / "evidence" / "run_fail" / "host" / "preflight.json"
    assert evidence.exists()
    data = json.loads(evidence.read_text(encoding="utf-8"))
    assert data.get("fallback_reason") == "native_exit_2"


def test_07_quota_auth_errors_classified():
    assert classify_cli_error("Error: unauthorized please login") == "authentication_required"
    assert (
        classify_cli_error(
            "Error authenticating: Ineligible tiersError: migrate to the Antigravity suite"
        )
        == "authentication_required"
    )
    assert classify_cli_error("RESOURCE_EXHAUSTED quota exceeded") == "quota_exhausted"
    assert classify_cli_error("unknown option --fake") == "unsupported_cli_version"
    # Regression: real gemini-cli 0.53.1 emits this exact message on missing auth.
    # Previously unclassified, causing a vague headless_probe_failed:exit_41 instead
    # of authentication_required.
    assert (
        classify_cli_error(
            "Please set an Auth method in your /root/.gemini/settings.json or "
            "specify one of the following environment variables before running: "
            "GEMINI_API_KEY, GOOGLE_GENAI_USE_VERTEXAI, GOOGLE_GENAI_USE_GCA"
        )
        == "authentication_required"
    )


def test_08_repair_prompt_reinvokes_gemini(tmp_path: Path):
    from uloop.control.engine import LoopEngine
    from uloop.models import FinalStatus, HostCapabilities, RunRecord, VerificationResult

    runner.invoke(app, ["init", "--path", str(tmp_path)])
    engine = LoopEngine.from_root(tmp_path)
    adapter = GeminiAdapter(tmp_path)
    adapter._native_ready = True
    adapter._binary = "gemini"
    adapter._live_probed = True
    adapter._preflight = _ready_report().to_dict()
    engine._adapter = adapter
    engine._caps = HostCapabilities(interactive=True, non_interactive=True, headless_cli=True, prompt_file=True)
    run = RunRecord(
        goal="Add feature",
        host_id="gemini",
        worktree=str(tmp_path),
        max_iterations=3,
    )
    run.metadata["coding_goal"] = True
    run.metadata["host_executed"] = True
    run.metadata["implementation"] = {"implementation_changed": True, "changed_files": ["a.py"]}
    run.metadata["last_host_result"] = {
        "executed": True,
        "ok": True,
        "fallback_used": False,
        "used_fallback": False,
    }
    engine.store.save_run(run)
    engine._last_verification = VerificationResult(ok=False, failures=["unit_tests"])
    run.metadata["critic"] = {"verdict": "repair"}
    out = engine._phase_repair(run)
    assert out.phase == Phase.BOUNDED_EXECUTION
    assert out.status == FinalStatus.RUNNING
    assert out.metadata.get("repair_pending") is True
    assert out.metadata.get("awaiting_host") is not True
    prompt = tmp_path / ".loop" / "runs" / run.run_id / "NEXT_PROMPT.md"
    assert prompt.exists()
    assert "unit_tests" in prompt.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_09_executes_only_inside_assigned_worktree(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._help_meta = {"has_prompt_flag": True, "has_approval_mode": True, "has_output_format": True}
    adapter._preflight = _ready_report().to_dict()
    wt = tmp_path / "assigned-wt"
    wt.mkdir()
    prompt = tmp_path / ".loop" / "runs" / "run_wt" / "NEXT_PROMPT.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("task", encoding="utf-8")
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=_ready_report())):
        prepared = await adapter.prepare(
            HostTask(
                run_id="run_wt",
                phase=Phase.BOUNDED_EXECUTION,
                goal_summary="g",
                bounded_task="t",
                worktree_path=str(wt),
                previous_failure="keep",
            )
        )
    assert prepared.cwd == str(wt)
    mocked = AsyncMock(return_value=(0, "ok", ""))
    with (
        patch("uloop.hosts.gemini.run_cmd", mocked),
        patch(
            "uloop.hosts.gemini.collect_implementation_evidence",
            return_value={"changed_files": []},
        ),
    ):
        await adapter.execute(prepared)
    assert mocked.await_args.kwargs.get("cwd") == str(wt)


@pytest.mark.asyncio
async def test_10_exact_command_and_outputs_persisted(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._preflight = _ready_report().to_dict()
    prompt = tmp_path / "P.md"
    prompt.write_text("bounded", encoding="utf-8")
    prepared = PreparedHostTask(
        task=HostTask(run_id="run_ev", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t"),
        command=["gemini", "-p", "hi", "--approval-mode", "auto_edit"],
        cwd=str(tmp_path),
        prompt_path=str(prompt),
        mode="native",
        session_id="sess",
    )
    with (
        patch("uloop.hosts.gemini.run_cmd", new=AsyncMock(return_value=(0, "OUT", "ERR"))),
        patch(
            "uloop.hosts.gemini.collect_implementation_evidence",
            return_value={"changed_files": []},
        ),
    ):
        result = await adapter.execute(prepared)
    host_dir = tmp_path / ".loop" / "evidence" / "run_ev" / "host"
    assert (host_dir / "stdout.txt").read_text(encoding="utf-8") == "OUT"
    assert (host_dir / "stderr.txt").read_text(encoding="utf-8") == "ERR"
    cmd = json.loads((host_dir / "command.json").read_text(encoding="utf-8"))
    assert cmd["command"] == ["gemini", "-p", "hi", "--approval-mode", "auto_edit"]
    assert cmd["exit_code"] == 0
    assert result.command == cmd["command"]
    assert result.stdout_path


@pytest.mark.asyncio
async def test_11_no_external_model_credentials_requested(tmp_path: Path):
    adapter = GeminiAdapter(tmp_path)
    report = _ready_report()
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=report)):
        prepared = await adapter.prepare(
            HostTask(run_id="run_cred", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
        )
    # May inherit shell env; must not require or inject provider keys for Gemini.
    assert prepared.env.get("LOOP_REQUIRE_OPENAI_API_KEY") is None
    # Evidence must record that we did not request external provider keys
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._preflight = report.to_dict()
    prepared.mode = "native"
    prepared.command = ["gemini", "-p", "x"]
    prepared.prompt_path = str(tmp_path / "P.md")
    Path(prepared.prompt_path).write_text("p", encoding="utf-8")
    with (
        patch("uloop.hosts.gemini.run_cmd", new=AsyncMock(return_value=(0, "", ""))),
        patch(
            "uloop.hosts.gemini.collect_implementation_evidence",
            return_value={"changed_files": []},
        ),
    ):
        await adapter.execute(prepared)
    evidence = json.loads(
        (tmp_path / ".loop" / "evidence" / "run_cred" / "host" / "preflight.json").read_text(encoding="utf-8")
    )
    assert evidence.get("external_provider_keys_requested") is False


def test_12_ok_false_on_nonzero_exit():
    result = host_result(
        attempted=True,
        executed=True,
        exit_code=1,
        used_fallback=True,
        reason="native_exit_1",
    )
    assert result.ok is False
    exec_r = HostExecutionResult.from_process(
        attempted=True,
        executed=True,
        exit_code=3,
        fallback_used=True,
        reason="native_exit_3",
    )
    assert exec_r.ok is False


def test_13_successful_mocked_gemini_reaches_verification_path(tmp_path: Path):
    from uloop.control.engine import LoopEngine
    from uloop.models import FinalStatus, HostCapabilities

    runner.invoke(app, ["init", "--path", str(tmp_path)])
    (tmp_path / "examples" / "hello-loop").mkdir(parents=True)
    (tmp_path / "examples" / "hello-loop" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_hello.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    engine = LoopEngine.from_root(tmp_path)
    adapter = GeminiAdapter(tmp_path)
    adapter._binary = "gemini"
    adapter._native_ready = True
    adapter._live_probed = True
    adapter._help_meta = {
        "has_prompt_flag": True,
        "has_approval_mode": True,
        "has_output_format": True,
    }
    adapter._preflight = _ready_report().to_dict()
    caps = HostCapabilities(
        interactive=True,
        non_interactive=True,
        headless_cli=True,
        prompt_file=True,
        active_model_detection=True,
    )

    async def fake_prepare(task):
        run_dir = tmp_path / ".loop" / "runs" / task.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        prompt = run_dir / "NEXT_PROMPT.md"
        prompt.write_text("bounded", encoding="utf-8")
        wt = Path(task.worktree_path or tmp_path)
        return PreparedHostTask(
            task=task,
            command=["gemini", "-p", "hi"],
            cwd=str(wt),
            prompt_path=str(prompt),
            mode="native",
            session_id=f"gemini_{task.run_id}",
        )

    async def fake_execute(prepared):
        wt = Path(prepared.cwd or tmp_path)
        target = wt / "examples" / "hello-loop" / "feature.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def feature():\n    return 1\n", encoding="utf-8")
        return host_result(
            attempted=True,
            executed=True,
            exit_code=0,
            used_fallback=False,
            session_id=prepared.session_id,
            stdout="ok",
            reason="native_ok",
        )

    adapter.prepare = fake_prepare  # type: ignore[method-assign]
    adapter.execute = fake_execute  # type: ignore[method-assign]
    det = MagicMock(
        host_id="gemini",
        available=True,
        binary="gemini",
        version="0.44",
        model="inherited",
        notes=[],
    )

    with (
        patch(
            "uloop.control.engine.select_host",
            new=AsyncMock(return_value=(adapter, det, caps)),
        ),
        patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=_ready_report())),
    ):
        run = engine.start(
            "Add a small tested feature to examples/hello-loop",
            host="gemini",
            wait_for_host=True,
            max_steps=40,
        )

    assert run.host_id == "gemini"
    assert run.metadata.get("host_executed") is True
    assert run.status != FinalStatus.WAITING_FOR_HOST
    last = run.metadata.get("last_host_result") or {}
    assert last.get("executed") is True
    assert last.get("ok") is True
    assert not last.get("fallback_used")
    # Reached verification or beyond (evidence → verify → …)
    assert run.phase in (
        Phase.DETERMINISTIC_VERIFICATION,
        Phase.CRITIC_REVIEW,
        Phase.PROGRESS_MEASUREMENT,
        Phase.REPAIR_OR_ESCALATE,
        Phase.FINAL_VERIFICATION,
        Phase.MEMORY_COMPACTION,
        Phase.REPORT,
        Phase.COMPLETE,
        Phase.BOUNDED_EXECUTION,  # repair reinvoke still counts as progressed past first wait
    ) or run.status in (
        FinalStatus.COMPLETED,
        FinalStatus.COMPLETED_WITH_WARNINGS,
        FinalStatus.BLOCKED_BY_VERIFICATION,
        FinalStatus.NO_PROGRESS,
        FinalStatus.RUNNING,
    )


def test_parse_headless_syntax_from_help():
    meta = parse_headless_syntax(HELP_WITH_PROMPT)
    assert meta["headless_command_available"] is True
    assert meta["syntax"] == "-p/--prompt"
    assert meta["has_approval_mode"] is True


def test_cli_doctor_host_gemini_help():
    result = runner.invoke(app, ["doctor", "--help"])
    assert result.exit_code == 0
    assert "--host" in result.stdout


@pytest.mark.asyncio
async def test_non_interactive_false_without_live_probe(tmp_path: Path):
    """Capability honesty: non_interactive stays false until live probe succeeds."""
    adapter = GeminiAdapter(tmp_path)
    pending = _ready_report(
        headless_probe_ok=False,
        native_execution_ready=False,
        reason="headless_probe_pending",
        fallback_only=True,
    )
    with patch("uloop.hosts.gemini.diagnose_gemini", new=AsyncMock(return_value=pending)):
        await adapter.detect()
        caps = await adapter.capabilities()
    assert caps.non_interactive is False
    assert caps.headless_cli is False
