"""Generic subprocess host for shell-based coding agents."""

from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path

from uloop.hosts.base import HostAdapter
from uloop.hosts.util import run_cmd, terminate_tracked_process, which
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt


class SubprocessAdapter(HostAdapter):
    """
    Runs a configured shell command with the prompt file path.
    Config via env LOOP_SUBPROCESS_CMD as a template containing {prompt} and {cwd}.
    Without a configured command, falls back to prompt-file only.
    """

    host_id = "subprocess"
    display_name = "Generic Subprocess"

    def __init__(self, project_root: Path, command_template: str | None = None) -> None:
        self.project_root = project_root
        self.command_template = command_template

    async def detect(self) -> DetectionResult:
        sh = which("bash") or which("powershell") or which("cmd")
        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=sh,
            version="generic",
            model="inherited",
            notes=["Requires LOOP_SUBPROCESS_CMD for automated execution; else prompt-file."],
        )

    async def capabilities(self) -> HostCapabilities:
        has_cmd = bool(self.command_template)
        return HostCapabilities(
            interactive=True,
            non_interactive=has_cmd,
            headless_cli=has_cmd,
            prompt_file=True,
            session_resume=False,
        )

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        prompt_path = write_next_prompt(run_dir, task)
        cwd = str(task.worktree_path or self.project_root)
        cmd: list[str] | None = None
        mode = "prompt_file"
        if self.command_template:
            rendered = self.command_template.format(prompt=str(prompt_path), cwd=cwd, run_id=task.run_id)
            # shlex respects quoted segments, so a path containing a
            # space (very common on Windows: "C:\Program Files\...") is
            # kept as one argument instead of silently split apart by a
            # naive str.split(). posix=False on Windows preserves
            # backslashes literally rather than treating them as shlex
            # escape characters, which would otherwise mangle Windows
            # paths that happen to contain no quotes at all.
            raw_cmd = (
                rendered
                if isinstance(rendered, list)
                else shlex.split(rendered, posix=(sys.platform != "win32"))
            )
            cmd = [
                arg[1:-1] if (len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in ('"', "'")) else arg
                for arg in raw_cmd
            ]
            mode = "subprocess"
        return PreparedHostTask(
            task=task,
            command=cmd,
            cwd=cwd,
            prompt_path=str(prompt_path),
            mode=mode,
            session_id=f"sub_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        if not task.command:
            return HostResult(
                ok=True,
                session_id=task.session_id,
                claimed_complete=False,
                used_fallback=True,
                attempted=False,
                executed=False,
                stdout=f"No LOOP_SUBPROCESS_CMD; prompt at {task.prompt_path}",
                cost_source="unavailable",
                artifacts=[task.prompt_path] if task.prompt_path else [],
            )
        started = time.monotonic()
        code, out, err = await run_cmd(
            task.command, cwd=task.cwd, env=task.env, timeout=1800, run_id=task.task.run_id
        )
        duration = time.monotonic() - started
        timed_out = code == 124
        not_found = code == 127
        # A command that genuinely ran -- even if it exited non-zero, timed
        # out, or the binary was missing -- was still ATTEMPTED (the OS was
        # asked to start it). EXECUTED means the process actually started
        # and produced a real exit code, which excludes "binary not found"
        # (127 here is run_cmd's own FileNotFoundError translation, not a
        # process the OS ever started).
        return HostResult(
            ok=code == 0,
            session_id=task.session_id,
            exit_code=code,
            stdout=out,
            stderr=err,
            claimed_complete=code == 0,
            used_fallback=False,
            attempted=True,
            executed=not not_found,
            cost_source="unavailable",
            artifacts=[task.prompt_path] if task.prompt_path else [],
            command=task.command,
            duration_seconds=round(duration, 3),
            timed_out=timed_out,
            reason=(
                "host_timeout" if timed_out
                else "host_binary_not_found" if not_found
                else None if code == 0
                else f"native_exit_{code}"
            ),
            error=(
                f"command timed out after {duration:.1f}s" if timed_out
                else f"command not found: {task.command[0]}" if not_found
                else None if code == 0
                else err or f"exit {code}"
            ),
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        return await self.execute(await self.prepare(task))

    async def cancel(self, session_id: str) -> None:
        """Terminate the tracked subprocess for this session, if any is
        still running. Graceful (SIGTERM / taskkill) first, force-kill
        only if it does not exit promptly."""
        run_id = session_id.removeprefix("sub_")
        await terminate_tracked_process(run_id)

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=["subprocess"])
