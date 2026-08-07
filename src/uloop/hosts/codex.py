"""OpenAI Codex CLI host adapter with environment preflight."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter, host_result
from uloop.hosts.codex_env import (
    classify_cli_error,
    diagnose_codex,
    parse_retry_after,
    redact_secrets,
    write_host_evidence,
)
from uloop.hosts.util import run_cmd, terminate_tracked_process
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt


class CodexAdapter(CliCodingAgentAdapter):
    host_id = "codex"
    display_name = "OpenAI Codex CLI"
    binaries: ClassVar[list[str]] = ["codex"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template: ClassVar[list[str]] = [
        "exec",
        "Read and execute the bounded task in {prompt}. Stay within scope.",
    ]
    known_caps: ClassVar[dict] = {
        "session_resume": True,
        "mcp": True,
        "skills": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
        self._preflight: dict[str, Any] | None = None

    async def detect(self) -> DetectionResult:
        notes: list[str] = []
        ambiguity: list[str] = []
        # Quick preflight on detect (full YAML skill scan is via doctor/inspect).
        report = await diagnose_codex(repair=False, deep=False)
        self._preflight = report.to_dict()
        self._binary = report.binary
        self._version = report.version
        self._headless_ok = bool(report.headless_command_available)
        self._native_ready = bool(report.native_execution_ready)
        self._preflight_reason = report.reason

        if not report.binary_available:
            return DetectionResult(
                host_id=self.host_id,
                available=False,
                error="codex binary not found on PATH",
                notes=[report.recommended_action or ""],
            )

        if report.native_execution_ready:
            notes.append("Codex native execution ready.")
        else:
            notes.append(
                f"Codex not native-ready ({report.reason}); prompt-file fallback."
            )
            if report.recommended_action:
                notes.append(report.recommended_action)
            ambiguity.append(report.reason or "environment_invalid")

        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=report.binary,
            version=report.version,
            model="inherited",
            notes=notes,
            ambiguity=ambiguity,
        )

    async def capabilities(self) -> HostCapabilities:
        native = bool(self._native_ready)
        return HostCapabilities(
            interactive=True,
            non_interactive=native,
            headless_cli=native,
            prompt_file=True,
            active_model_detection=True,
            session_resume=True,
            skills=True,
            mcp=True,
            structured_output=False,
        )

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        # Refresh preflight if detect() was skipped
        if self._preflight is None:
            await self.detect()
        return await super().prepare(task)

    async def execute(self, task: PreparedHostTask) -> HostResult:
        evidence_root = self.project_root / ".loop" / "evidence" / task.task.run_id
        preflight = self._preflight or {}
        cmd = list(task.command or [])

        evidence: dict[str, Any] = {
            "host": self.host_id,
            "binary": self._binary,
            "version": self._version,
            "preflight": {
                "binary_available": preflight.get("binary_available"),
                "headless_command_available": preflight.get("headless_command_available"),
                "environment_valid": preflight.get("environment_valid"),
                "authentication_valid": preflight.get("authentication_valid"),
                "native_execution_ready": preflight.get("native_execution_ready"),
                "reason": preflight.get("reason"),
            },
            "skill_validation": preflight.get("skill_summary"),
            "model_cache_validation": preflight.get("model_cache"),
            "command_attempted": cmd,
            "mode": task.mode,
            "prompt_path": task.prompt_path,
        }

        if task.mode != "native" or not task.command:
            reason = self._preflight_reason or "prompt_file_fallback"
            evidence.update(
                {
                    "attempted": True,
                    "executed": False,
                    "exit_code": None,
                    "fallback_reason": reason,
                    "stdout_path": None,
                    "stderr_path": None,
                }
            )
            write_host_evidence(evidence_root, evidence)
            result = host_result(
                attempted=True,
                executed=False,
                exit_code=None,
                used_fallback=True,
                session_id=task.session_id,
                stdout=f"[codex] Prompt-file fallback: {task.prompt_path}",
                artifacts=[task.prompt_path] if task.prompt_path else [],
                reason=reason,
            )
            return result

        code, out, err = await run_cmd(
            task.command,
            cwd=task.cwd,
            env=task.env,
            timeout=1800,
            run_id=task.task.run_id,
        )
        host_dir = evidence_root / "host"
        host_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = host_dir / "stdout.txt"
        stderr_path = host_dir / "stderr.txt"
        stdout_path.write_text(redact_secrets(out), encoding="utf-8")
        stderr_path.write_text(redact_secrets(err), encoding="utf-8")
        evidence.update(
            {
                "attempted": True,
                "executed": True,
                "exit_code": code,
                "stdout_path": str(stdout_path),
                "stderr_path": str(stderr_path),
                "fallback_reason": None if code == 0 else f"native_exit_{code}",
            }
        )

        if code != 0:
            raw_exit_reason = f"native_exit_{code}"
            combined_output = f"{out}\n{err}"
            if code == 124:
                classified_reason = "host_timeout"
            elif code == 127:
                classified_reason = "host_crashed"
            else:
                classified_reason = classify_cli_error(combined_output) or raw_exit_reason
            retry_after = parse_retry_after(combined_output)
            evidence.update(
                {
                    "raw_exit_reason": raw_exit_reason,
                    "classified_reason": classified_reason,
                    "retry_after": retry_after,
                }
            )
            write_host_evidence(evidence_root, evidence)
            (host_dir / "command.json").write_text(
                redact_secrets(json.dumps({"command": cmd, "cwd": task.cwd}, indent=2)),
                encoding="utf-8",
            )
            # Ensure prompt-file remains available as automatic fallback
            if task.prompt_path:
                write_next_prompt(
                    self.project_root / ".loop" / "runs" / task.task.run_id,
                    task.task,
                )
            result = host_result(
                attempted=True,
                executed=True,
                exit_code=code,
                used_fallback=True,
                session_id=task.session_id,
                stdout=out,
                stderr=err,
                claimed_complete=False,
                artifacts=[task.prompt_path] if task.prompt_path else [],
                error=f"Native Codex failed (exit {code}); prompt-file fallback at {task.prompt_path}",
                reason=classified_reason,
            )
            result.raw_exit_reason = raw_exit_reason
            result.classified_reason = classified_reason
            result.retry_after = retry_after
            return result

        write_host_evidence(evidence_root, evidence)
        (host_dir / "command.json").write_text(
            redact_secrets(json.dumps({"command": cmd, "cwd": task.cwd}, indent=2)),
            encoding="utf-8",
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

    async def cancel(self, session_id: str) -> None:
        """Terminate tracked process for this session_id."""
        run_id = session_id.split("_", 1)[-1] if "_" in session_id else session_id
        await terminate_tracked_process(run_id)

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(
            session_id=session_id,
            logs=["codex"],
            raw={"preflight": self._preflight or {}},
        )
