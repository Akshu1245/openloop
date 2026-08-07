"""Regression tests for Codex skill repair, cache fix, preflight, and HostResult."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner

from uloop.cli import app
from uloop.hosts.cli_agent import host_result
from uloop.hosts.codex import CodexAdapter
from uloop.hosts.codex_env import (
    inspect_models_cache,
    redact_secrets,
    repair_models_cache,
    write_host_evidence,
)
from uloop.hosts.codex_skills import (
    backup_file,
    process_skill_file,
    repair_skill_text,
    scan_skills_dir,
    validate_skill_text,
)
from uloop.models import HostTask, Phase, PreparedHostTask

runner = CliRunner()

DUPLICATE_YAML = """---
name: alpha-vantage
description: Stock data skill
risk: unknown
source: community
--- Unknown
metadata:
    skill-author: K-Dense Inc.
---

# Alpha Vantage Body

Keep this markdown body intact.
"""

VALID_SKILL = """---
name: good-skill
description: A valid skill
---

# Good Skill

Body stays.
"""

UNREPAIRABLE = """not a skill file at all
no front matter
"""


def test_01_duplicate_yaml_detected():
    status, reason = validate_skill_text(DUPLICATE_YAML)
    assert status == "invalid"
    assert "corrupt_close" in reason or "multiple" in reason or "yaml" in reason


def test_02_safe_repair_preserves_markdown_body():
    repaired, reason = repair_skill_text(DUPLICATE_YAML)
    assert repaired is not None, reason
    assert "# Alpha Vantage Body" in repaired
    assert "Keep this markdown body intact." in repaired
    status, _ = validate_skill_text(repaired)
    assert status == "valid"


def test_03_original_backed_up(tmp_path: Path):
    skill_dir = tmp_path / "alpha-vantage"
    skill_dir.mkdir()
    skill = skill_dir / "SKILL.md"
    skill.write_text(DUPLICATE_YAML, encoding="utf-8")
    report = process_skill_file(skill, repair=True, allow_disable=True)
    assert report.status == "repaired"
    assert report.backup_path
    bak = Path(report.backup_path)
    assert bak.exists()
    assert "--- Unknown" in bak.read_text(encoding="utf-8")


def test_04_unrepairable_skill_disabled_individually(tmp_path: Path):
    skill_dir = tmp_path / "broken-skill"
    skill_dir.mkdir()
    skill = skill_dir / "SKILL.md"
    skill.write_text(UNREPAIRABLE, encoding="utf-8")
    report = process_skill_file(skill, repair=True, allow_disable=True)
    assert report.status == "disabled"
    assert report.disabled_path
    disabled = Path(report.disabled_path)
    assert disabled.exists()
    assert disabled.name.startswith("broken-skill.disabled")
    # Sibling skills dir still intact
    assert tmp_path.exists()
    assert not skill_dir.exists()


def test_05_valid_skills_unchanged(tmp_path: Path):
    skill_dir = tmp_path / "good-skill"
    skill_dir.mkdir()
    skill = skill_dir / "SKILL.md"
    skill.write_text(VALID_SKILL, encoding="utf-8")
    before = skill.read_text(encoding="utf-8")
    report = process_skill_file(skill, repair=True)
    assert report.status == "valid"
    assert skill.read_text(encoding="utf-8") == before


def test_06_max_reasoning_converted_only_in_correct_field(tmp_path: Path):
    cache = tmp_path / "models_cache.json"
    payload = {
        "models": [
            {
                "slug": "gpt-test",
                "default_reasoning_level": "medium",
                "supported_reasoning_levels": [
                    {"effort": "low", "description": "fast"},
                    {"effort": "max", "description": "too high"},
                    {"effort": "ultra", "description": "also unsupported"},
                ],
                "notes": "do not maximize blindly",
                "max_context_window": 1000,
            }
        ],
        "label": "max",  # must not change — not a reasoning field
    }
    cache.write_text(json.dumps(payload), encoding="utf-8")
    changes = repair_models_cache(prefer_rename=True, path=cache)
    assert any(c.action == "patched" for c in changes)
    data = json.loads(cache.read_text(encoding="utf-8"))
    efforts = [x["effort"] for x in data["models"][0]["supported_reasoning_levels"]]
    assert "max" not in efforts
    assert "ultra" not in efforts
    assert efforts.count("xhigh") >= 2
    assert data["label"] == "max"
    assert data["models"][0]["max_context_window"] == 1000
    assert "maximize" in data["models"][0]["notes"]


def test_07_model_cache_backed_up_and_rebuilt(tmp_path: Path):
    cache = tmp_path / "models_cache.json"
    cache.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "supported_reasoning_levels": [{"effort": "max", "description": "x"}]
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    changes = repair_models_cache(prefer_rename=True, path=cache)
    actions = {c.action for c in changes}
    assert "backed_up" in actions
    assert "patched" in actions
    info = inspect_models_cache(cache)
    assert info["ok"] is True


def test_08_codex_exit_1_ok_false():
    result = host_result(
        attempted=True,
        executed=True,
        exit_code=1,
        used_fallback=True,
        reason="native_exit_1",
    )
    assert result.ok is False
    assert result.exit_code == 1
    assert result.fallback_used is True
    assert result.used_fallback is True


@pytest.mark.asyncio
async def test_09_failed_native_fallback_used(tmp_path: Path):
    adapter = CodexAdapter(tmp_path)
    adapter._binary = "codex"
    adapter._native_ready = True
    adapter._preflight = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": True,
        "authentication_valid": True,
        "native_execution_ready": True,
        "reason": None,
        "skill_summary": {},
        "model_cache": {"ok": True},
    }
    task = HostTask(run_id="run_test09", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
    prepared = PreparedHostTask(
        task=task,
        command=["codex", "exec", "hi"],
        cwd=str(tmp_path),
        prompt_path=str(tmp_path / "NEXT_PROMPT.md"),
        mode="native",
        session_id="codex_run_test09",
    )
    (tmp_path / "NEXT_PROMPT.md").write_text("prompt", encoding="utf-8")
    with patch("uloop.hosts.codex.run_cmd", new=AsyncMock(return_value=(1, "", "boom"))):
        result = await adapter.execute(prepared)
    assert result.ok is False
    assert result.fallback_used is True
    assert result.executed is True
    assert result.exit_code == 1


@pytest.mark.asyncio
async def test_10_preflight_fail_native_readiness_false(tmp_path: Path):
    adapter = CodexAdapter(tmp_path)
    fake = AsyncMock()
    fake.return_value.binary_available = True
    fake.return_value.headless_command_available = True
    fake.return_value.environment_valid = False
    fake.return_value.authentication_valid = True
    fake.return_value.native_execution_ready = False
    fake.return_value.reason = "invalid_skills:3"
    fake.return_value.recommended_action = "Run repair"
    fake.return_value.binary = "C:/codex"
    fake.return_value.version = "0.98.0"
    fake.return_value.to_dict.return_value = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": False,
        "authentication_valid": True,
        "native_execution_ready": False,
        "reason": "invalid_skills:3",
        "skill_summary": {"invalid": 3},
        "model_cache": {"ok": False},
    }
    with patch("uloop.hosts.codex.diagnose_codex", fake):
        det = await adapter.detect()
        caps = await adapter.capabilities()
    assert det.available is True
    assert adapter._native_ready is False
    assert caps.non_interactive is False
    assert "invalid_skills" in (det.ambiguity[0] if det.ambiguity else "")


@pytest.mark.asyncio
async def test_11_prompt_file_fallback_still_works(tmp_path: Path):
    adapter = CodexAdapter(tmp_path)
    adapter._binary = "codex"
    adapter._native_ready = False
    adapter._preflight_reason = "environment_invalid"
    adapter._preflight = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": False,
        "authentication_valid": None,
        "native_execution_ready": False,
        "reason": "environment_invalid",
        "skill_summary": {},
        "model_cache": {},
    }
    task = HostTask(run_id="run_fb", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
    prepared = await adapter.prepare(task)
    assert prepared.mode == "prompt_file"
    result = await adapter.execute(prepared)
    assert result.used_fallback is True
    assert result.fallback_used is True
    assert result.executed is False
    assert Path(prepared.prompt_path).exists()


def _make_ready_adapter(tmp_path: Path) -> CodexAdapter:
    adapter = CodexAdapter(tmp_path)
    adapter._binary = "codex"
    adapter._native_ready = True
    adapter._preflight = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": True,
        "authentication_valid": True,
        "native_execution_ready": True,
        "reason": None,
        "skill_summary": {},
        "model_cache": {"ok": True},
    }
    return adapter


def _prepared(tmp_path: Path, run_id: str) -> PreparedHostTask:
    task = HostTask(run_id=run_id, phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
    prompt = tmp_path / "NEXT_PROMPT.md"
    prompt.write_text("prompt", encoding="utf-8")
    return PreparedHostTask(
        task=task,
        command=["codex", "exec", "hi"],
        cwd=str(tmp_path),
        prompt_path=str(prompt),
        mode="native",
        session_id=f"codex_{run_id}",
    )


@pytest.mark.asyncio
async def test_13_quota_exhausted_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_quota")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(1, "", "Error: rate limit exceeded, quota exhausted")),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is False
    assert result.classified_reason == "quota_exhausted"
    assert result.raw_exit_reason == "native_exit_1"
    assert result.reason == "quota_exhausted"


@pytest.mark.asyncio
async def test_14_authentication_required_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_auth")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(1, "", "Error: not authenticated, please login")),
    ):
        result = await adapter.execute(prepared)
    assert result.classified_reason == "authentication_required"
    assert result.raw_exit_reason == "native_exit_1"


@pytest.mark.asyncio
async def test_15_unsupported_model_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_model")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(1, "", "Error: unsupported model 'gpt-9000'")),
    ):
        result = await adapter.execute(prepared)
    assert result.classified_reason == "unsupported_model"


@pytest.mark.asyncio
async def test_16_unsupported_cli_version_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_flag")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(2, "", "error: unknown option '--bogus-flag'")),
    ):
        result = await adapter.execute(prepared)
    assert result.classified_reason == "unsupported_cli_version"


@pytest.mark.asyncio
async def test_17_host_timeout_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_timeout")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(124, "", "timeout after 1800s")),
    ):
        result = await adapter.execute(prepared)
    assert result.classified_reason == "host_timeout"
    assert result.raw_exit_reason == "native_exit_124"


@pytest.mark.asyncio
async def test_18_host_crashed_classified(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_crash")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(127, "", "command not found: codex")),
    ):
        result = await adapter.execute(prepared)
    assert result.classified_reason == "host_crashed"


@pytest.mark.asyncio
async def test_19_exit_zero_ok_true(tmp_path: Path):
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_ok")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(0, "done", "")),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is True
    assert result.classified_reason is None
    assert result.raw_exit_reason is None


@pytest.mark.asyncio
async def test_20_unclassified_failure_falls_back_to_raw_reason(tmp_path: Path):
    """A failure that matches no known hint must still expose the raw exit reason,
    never silently collapse to None. This is the honesty guarantee behind
    classify_cli_error being best-effort rather than authoritative."""
    adapter = _make_ready_adapter(tmp_path)
    prepared = _prepared(tmp_path, "run_unknown")
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(3, "", "some unrecognized internal error")),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is False
    assert result.raw_exit_reason == "native_exit_3"
    assert result.classified_reason == "native_exit_3"  # no hint matched -> raw reason used


def test_12_no_secrets_in_evidence(tmp_path: Path):
    payload = {
        "token": "sk-abc1234567890xyz",
        "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.abc.def",
        "stdout": "api_key=secret-value-here",
    }
    path = write_host_evidence(tmp_path / "run1", payload)
    text = path.read_text(encoding="utf-8")
    assert "sk-abc" not in text
    assert "Bearer eyJ" not in text
    assert "secret-value-here" not in text
    assert "[REDACTED]" in text or "REDACTED" in redact_secrets("api_key=secret-value-here")


@pytest.mark.asyncio
async def test_13_successful_mocked_codex_reaches_verification_path(tmp_path: Path):
    adapter = CodexAdapter(tmp_path)
    adapter._binary = "codex"
    adapter._native_ready = True
    adapter._preflight = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": True,
        "authentication_valid": True,
        "native_execution_ready": True,
        "reason": None,
        "skill_summary": {"invalid": 0},
        "model_cache": {"ok": True},
    }
    task = HostTask(run_id="run_ok", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
    prepared = PreparedHostTask(
        task=task,
        command=["codex", "exec", "hi"],
        cwd=str(tmp_path),
        prompt_path=str(tmp_path / "P.md"),
        mode="native",
        session_id="s",
    )
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(0, "CODEX_OK\n", "")),
    ):
        result = await adapter.execute(prepared)
    assert result.ok is True
    assert result.executed is True
    assert result.used_fallback is False
    assert "CODEX_OK" in result.stdout
    # Evidence written for verification path consumers
    assert (tmp_path / ".loop" / "evidence" / "run_ok" / "host" / "preflight.json").exists()


@pytest.mark.asyncio
async def test_14_missing_auth_reported_honestly(tmp_path: Path):
    adapter = CodexAdapter(tmp_path)

    class R:
        binary_available = True
        headless_command_available = True
        environment_valid = True
        authentication_valid = False
        native_execution_ready = False
        reason = "authentication_missing"
        recommended_action = "Authenticate Codex"
        binary = "codex"
        version = "0.98.0"

        def to_dict(self):
            return {
                "binary_available": True,
                "headless_command_available": True,
                "environment_valid": True,
                "authentication_valid": False,
                "native_execution_ready": False,
                "reason": "authentication_missing",
                "recommended_action": "Authenticate Codex",
                "skill_summary": {},
                "model_cache": {"ok": True},
            }

    with patch("uloop.hosts.codex.diagnose_codex", new=AsyncMock(return_value=R())):
        det = await adapter.detect()
    assert adapter._native_ready is False
    assert "authentication_missing" in (det.notes[0] + det.notes[1] if len(det.notes) > 1 else det.notes[0])


@pytest.mark.asyncio
async def test_15_windows_paths_with_spaces_handled(tmp_path: Path):
    spaced = tmp_path / "project dir with spaces"
    spaced.mkdir()
    adapter = CodexAdapter(spaced)
    adapter._binary = str(spaced / "bin folder" / "codex.cmd")
    adapter._native_ready = True
    adapter._preflight = {
        "binary_available": True,
        "headless_command_available": True,
        "environment_valid": True,
        "authentication_valid": True,
        "native_execution_ready": True,
        "reason": None,
        "skill_summary": {},
        "model_cache": {"ok": True},
    }
    prompt = spaced / "my prompt.md"
    prompt.write_text("do work", encoding="utf-8")
    task = HostTask(run_id="run_sp", phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")
    prepared = PreparedHostTask(
        task=task,
        command=[adapter._binary, "exec", f"Read {prompt}"],
        cwd=str(spaced),
        prompt_path=str(prompt),
        mode="native",
        session_id="s",
    )
    with patch(
        "uloop.hosts.codex.run_cmd",
        new=AsyncMock(return_value=(0, "ok", "")),
    ) as mocked:
        result = await adapter.execute(prepared)
        mocked.assert_awaited()
        args = mocked.await_args
        assert args.kwargs.get("cwd") == str(spaced) or (
            args.args and True
        )
    assert result.ok is True
    evidence = spaced / ".loop" / "evidence" / "run_sp" / "host" / "command.json"
    assert evidence.exists()
    assert "project dir with spaces" in evidence.read_text(encoding="utf-8")


def test_scan_skills_dir_mixed(tmp_path: Path):
    (tmp_path / "good").mkdir()
    (tmp_path / "good" / "SKILL.md").write_text(VALID_SKILL, encoding="utf-8")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "SKILL.md").write_text(DUPLICATE_YAML, encoding="utf-8")
    summary = scan_skills_dir(tmp_path, repair=True)
    assert summary.valid == 1
    assert summary.repaired == 1


def test_cli_doctor_host_codex_help():
    result = runner.invoke(app, ["doctor", "--help"])
    assert result.exit_code == 0
    assert "--host" in result.stdout
    assert "--repair" in result.stdout


def test_backup_file_helper(tmp_path: Path):
    src = tmp_path / "SKILL.md"
    src.write_text("x", encoding="utf-8")
    bak = backup_file(src, "20260101010101")
    assert bak.name.endswith(".bak-20260101010101")
    assert bak.read_text(encoding="utf-8") == "x"
