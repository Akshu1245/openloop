"""
Regression tests for:
  - the reported bug where SubprocessAdapter.execute() left
    attempted/executed at their False default even when the command
    genuinely ran;
  - the orphaned-process bug where a timeout abandoned the OS process
    instead of killing it;
  - SubprocessAdapter.cancel() being a real no-op.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from uloop.hosts.subprocess_host import SubprocessAdapter
from uloop.hosts.util import process_alive, run_cmd, terminate_tracked_process
from uloop.models import HostTask, Phase

PY = sys.executable


def _task(run_id: str = "run_test") -> HostTask:
    return HostTask(run_id=run_id, phase=Phase.BOUNDED_EXECUTION, goal_summary="g", bounded_task="t")


@pytest.mark.asyncio
async def test_successful_command_reports_attempted_and_executed(tmp_path: Path):
    script = tmp_path / "agent.py"
    script.write_text("import sys; print('did work'); sys.exit(0)\n", encoding="utf-8")
    adapter = SubprocessAdapter(tmp_path, command_template=f'"{PY}" "{script}"')
    prepared = await adapter.prepare(_task())
    result = await adapter.execute(prepared)

    assert result.ok is True, result.stderr or result.error
    assert result.attempted is True
    assert result.executed is True
    assert result.exit_code == 0
    assert result.duration_seconds is not None
    assert result.duration_seconds >= 0
    assert result.timed_out is False


@pytest.mark.asyncio
async def test_failing_command_was_still_attempted_and_executed(tmp_path: Path):
    """A non-zero exit is a real failure, but the process DID run --
    attempted/executed must stay True; only `ok` should be False."""
    script = tmp_path / "fail.py"
    script.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
    adapter = SubprocessAdapter(tmp_path, command_template=f'"{PY}" "{script}"')
    prepared = await adapter.prepare(_task())
    result = await adapter.execute(prepared)

    assert result.ok is False
    assert result.attempted is True
    assert result.executed is True
    assert result.exit_code == 3
    assert result.reason == "native_exit_3"


@pytest.mark.asyncio
async def test_missing_binary_is_attempted_but_not_executed(tmp_path: Path):
    """The OS was asked to start the process (attempted), but no process
    ever actually started (not executed) -- these must be distinguishable."""
    adapter = SubprocessAdapter(
        tmp_path, command_template="definitely-not-a-real-binary-xyz --flag"
    )
    prepared = await adapter.prepare(_task())
    result = await adapter.execute(prepared)

    assert result.attempted is True
    assert result.executed is False
    assert result.ok is False
    assert result.reason == "host_binary_not_found"


@pytest.mark.asyncio
async def test_no_command_template_is_neither_attempted_nor_executed(tmp_path: Path):
    """Falling back to prompt-file mode (no LOOP_SUBPROCESS_CMD) must not
    claim any execution happened."""
    adapter = SubprocessAdapter(tmp_path, command_template=None)
    prepared = await adapter.prepare(_task())
    result = await adapter.execute(prepared)

    assert result.attempted is False
    assert result.executed is False
    assert result.used_fallback is True


@pytest.mark.asyncio
async def test_timeout_is_reported_and_process_is_not_orphaned(tmp_path: Path):
    """Regression test for the orphan-process bug: asyncio.wait_for()
    timing out previously abandoned the OS process instead of killing it."""
    pid_file = tmp_path / "pid.txt"
    script = tmp_path / "stuck.py"
    script.write_text(
        f"import os, time; open(r'{pid_file}', 'w').write(str(os.getpid())); time.sleep(60)\n",
        encoding="utf-8",
    )

    code, _out, err = await run_cmd([PY, str(script)], timeout=1, run_id="run_timeout_test")
    assert code == 124
    assert "timeout" in err

    await asyncio.sleep(0.5)
    pid = int(pid_file.read_text().strip())
    # Windows raises OSError(WinError 87) for a dead pid; use the shared
    # cross-platform helper rather than assuming ProcessLookupError.
    assert process_alive(pid) is False


@pytest.mark.asyncio
async def test_subprocess_execute_reports_timeout_honestly(tmp_path: Path):
    script = tmp_path / "stuck.py"
    script.write_text("import time; time.sleep(60)\n", encoding="utf-8")
    adapter = SubprocessAdapter(tmp_path, command_template=f'"{PY}" "{script}"')
    prepared = await adapter.prepare(_task("run_exec_timeout"))

    import uloop.hosts.subprocess_host as mod

    original_run_cmd = mod.run_cmd

    async def _short_timeout_run_cmd(*args, **kwargs):
        kwargs["timeout"] = 1
        return await original_run_cmd(*args, **kwargs)

    mod.run_cmd = _short_timeout_run_cmd
    try:
        result = await adapter.execute(prepared)
    finally:
        mod.run_cmd = original_run_cmd

    assert result.timed_out is True
    assert result.attempted is True
    assert result.executed is True
    assert result.ok is False
    assert result.reason == "host_timeout"
    assert "timed out" in (result.error or "")


@pytest.mark.asyncio
async def test_cancel_terminates_running_process(tmp_path: Path):
    """Regression test: SubprocessAdapter.cancel() was previously a
    complete no-op (`return None`)."""
    pid_file = tmp_path / "pid.txt"
    script = tmp_path / "stuck.py"
    script.write_text(
        f"import os, time; open(r'{pid_file}', 'w').write(str(os.getpid())); time.sleep(60)\n",
        encoding="utf-8",
    )

    run_task = asyncio.create_task(
        run_cmd([PY, str(script)], timeout=30, run_id="run_cancel_test")
    )
    # Wait until the child has written its pid (Windows process start can
    # take longer than a fixed 300ms sleep under load).
    for _ in range(50):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        await asyncio.sleep(0.1)
    pid = int(pid_file.read_text().strip())
    assert process_alive(pid) is True

    adapter = SubprocessAdapter(tmp_path)
    await adapter.cancel("sub_run_cancel_test")
    for _ in range(50):
        if not process_alive(pid):
            break
        await asyncio.sleep(0.1)

    assert process_alive(pid) is False

    run_task.cancel()
    try:
        await run_task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_cancel_with_no_tracked_process_is_a_safe_noop(tmp_path: Path):
    result = await terminate_tracked_process("run_never_existed")
    assert result is False
    adapter = SubprocessAdapter(tmp_path)
    await adapter.cancel("sub_run_never_existed")  # must not raise


@pytest.mark.asyncio
async def test_process_registry_is_cleaned_up_after_normal_completion(tmp_path: Path):
    script = tmp_path / "quick.py"
    script.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    await run_cmd([PY, str(script)], timeout=5, run_id="run_cleanup_test")
    # Nothing left to terminate -- the registry entry must have been
    # removed once the process finished normally.
    assert await terminate_tracked_process("run_cleanup_test") is False


@pytest.mark.asyncio
async def test_command_template_respects_quoted_paths_with_spaces(tmp_path: Path):
    """Regression test: a naive str.split() previously broke any path
    containing a space (e.g. Windows "C:\\Program Files\\...") into
    multiple wrong arguments."""
    space_dir = tmp_path / "my agent dir"
    space_dir.mkdir()
    script = space_dir / "agent.py"
    script.write_text("print('ran ok')\n", encoding="utf-8")

    adapter = SubprocessAdapter(tmp_path, command_template=f'"{PY}" "{script}"')
    prepared = await adapter.prepare(_task())
    assert prepared.command == [PY, str(script)]

    result = await adapter.execute(prepared)
    assert result.ok is True
    assert "ran ok" in result.stdout
