"""Gemini CLI / Antigravity host adapter with environment preflight."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter, host_result
from uloop.hosts.gemini_env import (
    build_headless_command,
    classify_cli_error,
    diagnose_gemini,
    gemini_subprocess_env,
    parse_retry_after,
    probe_headless_invocation,
    redact_secrets,
    write_host_evidence,
)
from uloop.hosts.util import run_cmd, terminate_tracked_process
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostExecutionResult,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt
from uloop.verify.implementation import collect_implementation_evidence


class GeminiAdapter(CliCodingAgentAdapter):
    host_id = "gemini"
    display_name = "Gemini CLI / Antigravity"
    binaries: ClassVar[list[str]] = ["gemini", "antigravity"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template: ClassVar[list[str] | None] = ["-p", "{prompt}"]
    known_caps: ClassVar[dict] = {
        "mcp": True,
        "skills": True,
        "session_resume": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
        self._preflight: dict[str, Any] | None = None
        self._help_meta: dict[str, Any] = {}
        self._live_probed: bool = False

    async def detect(self) -> DetectionResult:
        notes: list[str] = []
        ambiguity: list[str] = []
        # Shallow detect: binary/help/auth only. Live probe runs in prepare().
        report = await diagnose_gemini(deep=False, live_probe=False)
        self._preflight = report.to_dict()
        self._binary = report.binary
        self._version = report.version
        self._help_meta = (report.probes.get("binary") or {}).get("help_meta") or {}
        self._headless_ok = bool(report.headless_command_available)
        # Honesty: non_interactive stays false until a real headless probe succeeds.
        self._native_ready = bool(report.native_execution_ready)
        self._preflight_reason = report.reason

        if not report.binary_available:
            return DetectionResult(
                host_id=self.host_id,
                available=False,
                error="gemini/antigravity binary not found on PATH",
                notes=[report.recommended_action or ""],
            )

        if report.headless_command_available:
            notes.append(
                f"Headless syntax detected ({report.headless_syntax or '-p/--prompt'}); "
                "live probe deferred until prepare."
            )
        else:
            notes.append("Could not confirm documented non-interactive syntax; prompt-file fallback.")
            ambiguity.append(report.reason or "gemini_headless_syntax_missing")

        if report.authentication_valid is False:
            notes.append("Gemini auth material not found.")
            ambiguity.append("authentication_missing")
        elif report.authentication_valid:
            notes.append("Gemini auth material present (oauth/api).")

        if report.native_execution_ready:
            notes.append("Gemini native execution ready.")
        else:
            notes.append(f"Gemini not native-ready yet ({report.reason}); will probe before execute.")

        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=report.binary,
            version=report.version,
            model=report.model or "inherited",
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

    async def _ensure_live_probe(self) -> dict[str, Any]:
        """Run real headless probe once; only then claim native readiness."""
        if self._live_probed and self._preflight is not None:
            return self._preflight
        report = await diagnose_gemini(deep=True, live_probe=True)
        self._preflight = report.to_dict()
        self._binary = report.binary or self._binary
        self._version = report.version or self._version
        self._help_meta = (report.probes.get("binary") or {}).get("help_meta") or self._help_meta
        self._headless_ok = bool(report.headless_command_available)
        self._native_ready = bool(report.native_execution_ready)
        self._preflight_reason = report.reason
        self._live_probed = True
        return self._preflight

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        if self._preflight is None:
            await self.detect()
        await self._ensure_live_probe()

        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        existing = run_dir / "NEXT_PROMPT.md"
        # Preserve bounded repair prompts written by the engine.
        if task.previous_failure and existing.is_file():
            prompt_path = existing
        else:
            prompt_path = write_next_prompt(run_dir, task)

        cwd = str(task.worktree_path or self.project_root)
        if self._binary and self._native_ready:
            # Prefer stdin for full prompt; -p carries a short instruction (documented).
            short = (
                "Execute the bounded Universal Loop task provided on stdin. "
                "Stay within scope. Do not deploy, push protected branches, or access secrets."
            )
            cmd = build_headless_command(
                self._binary,
                short,
                help_meta=self._help_meta,
                approval_mode="auto_edit",
                for_probe=False,
            )
            return PreparedHostTask(
                task=task,
                command=cmd,
                cwd=cwd,
                env={**gemini_subprocess_env(), **task.host_home_env},
                prompt_path=str(prompt_path),
                mode="native",
                session_id=f"{self.host_id}_{task.run_id}",
            )

        return PreparedHostTask(
            task=task,
            command=None,
            cwd=cwd,
            prompt_path=str(prompt_path),
            mode="prompt_file",
            session_id=f"{self.host_id}_{task.run_id}",
        )

    def _to_host_result(
        self,
        *,
        execution: HostExecutionResult,
        stdout: str = "",
        stderr: str = "",
        error: str | None = None,
        artifacts: list[str] | None = None,
    ) -> HostResult:
        result = host_result(
            attempted=execution.attempted,
            executed=execution.executed,
            exit_code=execution.exit_code,
            used_fallback=execution.fallback_used,
            session_id=execution.session_id,
            stdout=stdout,
            stderr=stderr,
            claimed_complete=False,
            artifacts=artifacts,
            error=error,
            reason=execution.reason,
        )
        result.command = execution.command
        result.stdout_path = execution.stdout_path
        result.stderr_path = execution.stderr_path
        result.changed_files = list(execution.changed_files)
        result.execution = execution
        return result

    async def execute(self, task: PreparedHostTask) -> HostResult:
        evidence_root = self.project_root / ".loop" / "evidence" / task.task.run_id
        preflight = self._preflight or {}
        cmd = list(task.command or [])
        started = time.monotonic()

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
                "headless_probe_ok": preflight.get("headless_probe_ok"),
                "headless_syntax": preflight.get("headless_syntax"),
                "reason": preflight.get("reason"),
            },
            "command_attempted": cmd or None,
            "mode": task.mode,
            "prompt_path": task.prompt_path,
            "cwd": task.cwd,
            "external_provider_keys_requested": False,
        }

        if task.mode != "native" or not task.command:
            reason = self._preflight_reason or "prompt_file_fallback"
            execution = HostExecutionResult.from_process(
                attempted=True,
                executed=False,
                exit_code=None,
                fallback_used=True,
                command=None,
                session_id=task.session_id,
                reason=reason,
            )
            evidence.update(
                {
                    "attempted": True,
                    "executed": False,
                    "ok": False,
                    "exit_code": None,
                    "fallback_reason": reason,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                }
            )
            write_host_evidence(evidence_root, evidence)
            return self._to_host_result(
                execution=execution,
                stdout=f"[gemini] Prompt-file fallback: {task.prompt_path}",
                artifacts=[task.prompt_path] if task.prompt_path else [],
            )

        prompt_body = ""
        if task.prompt_path and Path(task.prompt_path).is_file():
            prompt_body = Path(task.prompt_path).read_text(encoding="utf-8")

        code, out, err = await run_cmd(
            task.command,
            cwd=task.cwd,
            env=task.env or gemini_subprocess_env(),
            timeout=1800,
            input_text=prompt_body or None,
            run_id=task.task.run_id,
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        host_dir = evidence_root / "host"
        host_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = host_dir / "stdout.txt"
        stderr_path = host_dir / "stderr.txt"
        stdout_path.write_text(redact_secrets(out), encoding="utf-8")
        stderr_path.write_text(redact_secrets(err), encoding="utf-8")
        (host_dir / "command.json").write_text(
            redact_secrets(
                json.dumps(
                    {
                        "command": cmd,
                        "cwd": task.cwd,
                        "exit_code": code,
                        "duration_ms": duration_ms,
                        "session_id": task.session_id,
                        "stdin_prompt": bool(prompt_body),
                    },
                    indent=2,
                )
            ),
            encoding="utf-8",
        )

        changed: list[str] = []
        if task.cwd:
            impl = collect_implementation_evidence(Path(task.cwd))
            changed = [
                f
                for f in list(impl.get("changed_files") or [])
                if f and not str(f).replace("\\", "/").startswith(".loop/")
            ]

        combined_output = f"{out}\n{err}"
        classified = classify_cli_error(combined_output)
        raw_exit_reason = f"native_exit_{code}"
        if code == 124:
            classified = "host_timeout"
        elif code == 127:
            classified = "host_crashed"
        fallback_reason = None if code == 0 else (classified or raw_exit_reason)
        retry_after = parse_retry_after(combined_output) if code != 0 else None
        execution = HostExecutionResult.from_process(
            attempted=True,
            executed=True,
            exit_code=code,
            fallback_used=code != 0,
            command=cmd,
            stdout_path=str(stdout_path),
            stderr_path=str(stderr_path),
            changed_files=changed,
            session_id=task.session_id,
            reason="native_ok" if code == 0 else fallback_reason,
        )
        evidence.update(
            {
                "attempted": True,
                "executed": True,
                "ok": execution.ok,
                "exit_code": code,
                "stdout_path": str(stdout_path),
                "stderr_path": str(stderr_path),
                "changed_files": changed,
                "duration_ms": duration_ms,
                "session_id": task.session_id,
                "fallback_reason": fallback_reason,
                "classified_error": classified,
                "raw_exit_reason": raw_exit_reason if code != 0 else None,
                "retry_after": retry_after,
            }
        )
        write_host_evidence(evidence_root, evidence)

        if code != 0:
            if task.prompt_path and not Path(task.prompt_path).exists():
                write_next_prompt(
                    self.project_root / ".loop" / "runs" / task.task.run_id,
                    task.task,
                )
            result = self._to_host_result(
                execution=execution,
                stdout=out,
                stderr=err,
                error=f"Native Gemini failed (exit {code}); prompt-file fallback at {task.prompt_path}",
                artifacts=[task.prompt_path] if task.prompt_path else [],
            )
            result.raw_exit_reason = raw_exit_reason
            result.classified_reason = classified
            result.retry_after = retry_after
            return result

        return self._to_host_result(
            execution=execution,
            stdout=out,
            stderr=err,
            artifacts=[task.prompt_path] if task.prompt_path else [],
        )

    async def cancel(self, session_id: str) -> None:
        """Terminate tracked process for this session_id."""
        run_id = session_id.split("_", 1)[-1] if "_" in session_id else session_id
        await terminate_tracked_process(run_id)

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(
            session_id=session_id,
            logs=["gemini"],
            raw={"preflight": self._preflight or {}},
        )


# Re-export probe helper for tests
__all__ = ["GeminiAdapter", "probe_headless_invocation"]
