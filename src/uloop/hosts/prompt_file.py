"""Prompt-file fallback host — always available, no API keys."""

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


class PromptFileAdapter(HostAdapter):
    host_id = "prompt_file"
    display_name = "Prompt File Fallback"

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root

    async def detect(self) -> DetectionResult:
        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=None,
            version="1.0",
            model="inherited",
            notes=["Always available. User or host consumes NEXT_PROMPT.md."],
        )

    async def capabilities(self) -> HostCapabilities:
        return HostCapabilities(
            interactive=True,
            non_interactive=False,
            prompt_file=True,
            session_resume=True,
            active_model_detection=False,
        )

    async def prepare(self, task: HostTask) -> PreparedHostTask:
        run_dir = self.project_root / ".loop" / "runs" / task.run_id
        prompt_path = write_next_prompt(run_dir, task)
        # marker for resume handoff
        status = run_dir / "HOST_STATUS.json"
        status.write_text(
            '{"state":"awaiting_host","prompt":"NEXT_PROMPT.md"}',
            encoding="utf-8",
        )
        return PreparedHostTask(
            task=task,
            prompt_path=str(prompt_path),
            cwd=str(task.worktree_path or self.project_root),
            mode="prompt_file",
            session_id=f"pf_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        # Does not invoke a model. Leaves prompt for the active coding agent / user.
        done_marker = Path(task.prompt_path or "").parent / "HOST_DONE.json"
        if done_marker.exists():
            return HostResult(
                ok=True,
                session_id=task.session_id,
                claimed_complete=True,
                stdout=done_marker.read_text(encoding="utf-8"),
                used_fallback=True,
                cost_source="unavailable",
                artifacts=[str(task.prompt_path)] if task.prompt_path else [],
            )
        return HostResult(
            ok=True,
            session_id=task.session_id,
            claimed_complete=False,
            stdout=f"Prompt written to {task.prompt_path}. Awaiting host execution.",
            used_fallback=True,
            cost_source="unavailable",
            artifacts=[str(task.prompt_path)] if task.prompt_path else [],
            error=None,
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        prepared = await self.prepare(task)
        prepared.session_id = session_id
        return await self.execute(prepared)

    async def cancel(self, session_id: str) -> None:
        return None

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=["prompt_file"])
