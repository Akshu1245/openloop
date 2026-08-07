"""ACP (Agent Client Protocol) adapter scaffold."""

from __future__ import annotations

from pathlib import Path

from uloop.hosts.base import HostAdapter
from uloop.hosts.util import which
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt


class ACPAdapter(HostAdapter):
    """
    Scaffold for ACP-compatible agents.
    Until an ACP client binary/session is confirmed, falls back to prompt-file.
    """

    host_id = "acp"
    display_name = "ACP Agent"

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root

    async def detect(self) -> DetectionResult:
        binary = which("acp") or which("agent-client")
        return DetectionResult(
            host_id=self.host_id,
            available=bool(binary),
            binary=binary,
            version=None,
            model="inherited",
            notes=["ACP scaffold: uses prompt-file unless ACP session transport is configured."],
            error=None if binary else "ACP client binary not found",
        )

    async def capabilities(self) -> HostCapabilities:
        return HostCapabilities(
            interactive=True,
            non_interactive=False,
            acp=True,
            prompt_file=True,
            structured_events=True,
        )

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        prompt_path = write_next_prompt(run_dir, task)
        return PreparedHostTask(
            task=task,
            prompt_path=str(prompt_path),
            cwd=str(task.worktree_path or self.project_root),
            mode="prompt_file",
            session_id=f"acp_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        return HostResult(
            ok=True,
            session_id=task.session_id,
            used_fallback=True,
            claimed_complete=False,
            stdout=f"ACP scaffold — consume prompt at {task.prompt_path}",
            cost_source="unavailable",
            artifacts=[task.prompt_path] if task.prompt_path else [],
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        return await self.execute(await self.prepare(task))

    async def cancel(self, session_id: str) -> None:
        return None

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=["acp_scaffold"])
