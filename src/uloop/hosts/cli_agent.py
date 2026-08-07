"""Shared scaffolding for CLI coding-agent hosts."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.base import HostAdapter
from uloop.hosts.util import run_cmd, terminate_tracked_process, version_from_output, which
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt


def host_result(
    *,
    attempted: bool,
    executed: bool,
    exit_code: int | None,
    used_fallback: bool,
    session_id: str | None = None,
    stdout: str = "",
    stderr: str = "",
    claimed_complete: bool = False,
    artifacts: list[str] | None = None,
    error: str | None = None,
    reason: str | None = None,
    cost_source: str = "unavailable",
) -> HostResult:
    """
    Aggregate HostResult.

    Rule: ok = executed and exit_code == 0.
    Never report ok=true for a non-zero exit or a non-executed fallback handoff.
    """
    ok = bool(executed and exit_code == 0)
    return HostResult(
        ok=ok,
        session_id=session_id,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        claimed_complete=claimed_complete,
        artifacts=artifacts or [],
        error=error,
        used_fallback=used_fallback,
        attempted=attempted,
        executed=executed,
        fallback_used=used_fallback,
        reason=reason or error,
        cost_source=cost_source,
    )


class CliCodingAgentAdapter(HostAdapter):
    """
    Base for hosts detected via PATH binary.
    Only claims capabilities that are probed or explicitly documented.
    Unknown automation → prompt-file fallback.
    """

    host_id = "cli_agent"
    display_name = "CLI Coding Agent"
    binaries: ClassVar[list[str]] = []
    version_args: ClassVar[list[str]] = ["--version"]
    # Placeholders: {prompt}, {cwd}, {run_id}
    headless_template: ClassVar[list[str] | None] = None
    known_caps: ClassVar[dict] = {}

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self._binary: str | None = None
        self._version: str | None = None
        self._headless_ok: bool | None = None
        self._native_ready: bool | None = None
        self._preflight_reason: str | None = None

    async def detect(self) -> DetectionResult:
        notes: list[str] = []
        ambiguity: list[str] = []
        binary = None
        for name in self.binaries:
            binary = which(name)
            if binary:
                break
        if not binary:
            self._native_ready = False
            self._headless_ok = False
            return DetectionResult(
                host_id=self.host_id,
                available=False,
                error=f"No binary found for {self.binaries}",
            )
        self._binary = binary
        _code, out, err = await run_cmd([binary, *self.version_args], timeout=15)
        ver = version_from_output(out or err)
        self._version = ver
        help_code, help_out, help_err = await run_cmd([binary, "--help"], timeout=15)
        help_text = (help_out + "\n" + help_err).lower()
        self._headless_ok = False
        if self.headless_template:
            first_flag = next((a for a in self.headless_template if a.startswith("-")), None)
            # Enable headless attempt only when help mentions a known non-interactive hint
            # or the specific flag appears. Failures still fall back to prompt-file.
            hints = ["-p", "--print", "--prompt", "--message", "exec", "run", "--yes", "--yolo"]
            confirmed = any(h in help_text for h in hints)
            if first_flag and first_flag.lower() in help_text:
                confirmed = True
            if confirmed and help_code == 0:
                self._headless_ok = True
                notes.append("Headless template available; will fall back to prompt-file on failure.")
            else:
                notes.append("Could not confirm non-interactive mode; using prompt-file fallback.")
                self._preflight_reason = "headless_command_unconfirmed"
        else:
            notes.append("No documented headless template; prompt-file fallback.")
            self._preflight_reason = "no_headless_template"

        # Base adapters: binary+help is not enough for native readiness.
        self._native_ready = bool(self._headless_ok)

        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=binary,
            version=ver,
            model="inherited",
            notes=notes,
            ambiguity=ambiguity,
        )

    async def capabilities(self) -> HostCapabilities:
        native = bool(self._native_ready)
        return HostCapabilities(
            interactive=True,
            # Do not report non_interactive solely because the binary exists.
            non_interactive=native,
            headless_cli=native,
            prompt_file=True,
            active_model_detection=False,
            session_resume=bool(self.known_caps.get("session_resume", False)),
            skills=bool(self.known_caps.get("skills", False)),
            mcp=bool(self.known_caps.get("mcp", False)),
            subagents=bool(self.known_caps.get("subagents", False)),
            hooks=bool(self.known_caps.get("hooks", False)),
            plugins=bool(self.known_caps.get("plugins", False)),
            browser=bool(self.known_caps.get("browser", False)),
            native_worktrees=bool(self.known_caps.get("native_worktrees", False)),
            token_reporting=bool(self.known_caps.get("token_reporting", False)),
            cost_reporting=bool(self.known_caps.get("cost_reporting", False)),
            structured_output=bool(self.known_caps.get("structured_output", False)),
        )

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        prompt_path = write_next_prompt(run_dir, task)
        cwd = str(task.worktree_path or self.project_root)
        cmd: list[str] | None = None
        mode = "prompt_file"
        if self._binary and self._native_ready and self.headless_template:
            cmd = [self._binary]
            for part in self.headless_template:
                cmd.append(part.format(prompt=str(prompt_path), cwd=cwd, run_id=task.run_id))
            mode = "native"
        return PreparedHostTask(
            task=task,
            command=cmd,
            cwd=cwd,
            env=dict(task.host_home_env),
            prompt_path=str(prompt_path),
            mode=mode,
            session_id=f"{self.host_id}_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        if task.mode != "native" or not task.command:
            reason = self._preflight_reason or "prompt_file_fallback"
            return host_result(
                attempted=True,
                executed=False,
                exit_code=None,
                used_fallback=True,
                session_id=task.session_id,
                stdout=f"[{self.host_id}] Prompt-file fallback: {task.prompt_path}",
                artifacts=[task.prompt_path] if task.prompt_path else [],
                reason=reason,
            )

        code, out, err = await run_cmd(
            task.command,
            cwd=task.cwd,
            env=task.env,
            timeout=1800,
            run_id=task.task.run_id,
        )
        if code != 0:
            return host_result(
                attempted=True,
                executed=True,
                exit_code=code,
                used_fallback=True,
                session_id=task.session_id,
                stdout=out,
                stderr=err,
                claimed_complete=False,
                artifacts=[task.prompt_path] if task.prompt_path else [],
                error=f"Native invoke failed (exit {code}); use prompt-file at {task.prompt_path}",
                reason=f"native_exit_{code}",
            )
        return host_result(
            attempted=True,
            executed=True,
            exit_code=code,
            used_fallback=False,
            session_id=task.session_id,
            stdout=out,
            stderr=err,
            claimed_complete=False,
            artifacts=[task.prompt_path] if task.prompt_path else [],
            reason="native_ok",
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        prepared = await self.prepare(task)
        prepared.session_id = session_id
        return await self.execute(prepared)

    async def cancel(self, session_id: str) -> None:
        """Terminate tracked process for this session_id."""
        run_id = session_id.split("_", 1)[-1] if "_" in session_id else session_id
        await terminate_tracked_process(run_id)

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=[self.host_id])
