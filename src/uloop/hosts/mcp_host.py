"""MCP-oriented host adapter scaffold."""

from __future__ import annotations

from pathlib import Path

from uloop.hosts.base import HostAdapter
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)
from uloop.prompts.compiler import write_next_prompt


class MCPHostAdapter(HostAdapter):
    """
    Treats MCP as a capability surface rather than a full coding host.
    Writes prompt packages that MCP-enabled hosts can consume.
    """

    host_id = "mcp"
    display_name = "MCP Agent Surface"

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root

    async def detect(self) -> DetectionResult:
        # MCP itself is not a single binary; availability is always "soft".
        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=None,
            version="scaffold",
            model="inherited",
            notes=["MCP scaffold — prompt package emission only; no standalone model calls."],
        )

    async def capabilities(self) -> HostCapabilities:
        return HostCapabilities(mcp=True, prompt_file=True, interactive=True)

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        prompt_path = write_next_prompt(run_dir, task)
        pkg = run_dir / "prompt-package.json"
        pkg.write_text(
            f'{{"type":"uloop.prompt_package","prompt":"NEXT_PROMPT.md","run_id":"{task.run_id}"}}',
            encoding="utf-8",
        )
        return PreparedHostTask(
            task=task,
            prompt_path=str(prompt_path),
            cwd=str(task.worktree_path or self.project_root),
            mode="prompt_file",
            session_id=f"mcp_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        return HostResult(
            ok=True,
            session_id=task.session_id,
            used_fallback=True,
            claimed_complete=False,
            stdout=f"MCP prompt package ready beside {task.prompt_path}",
            cost_source="unavailable",
            artifacts=[task.prompt_path] if task.prompt_path else [],
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        return await self.execute(await self.prepare(task))

    async def cancel(self, session_id: str) -> None:
        return None

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=["mcp_scaffold"])
