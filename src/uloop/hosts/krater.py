"""Krater platform host — prompt-package mode (no cookie scraping)."""

from __future__ import annotations

from pathlib import Path

from uloop.hosts.base import HostAdapter
from uloop.krater.workspace import export_krater_package, write_prompt_package
from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
    RunRecord,
)
from uloop.prompts.compiler import write_next_prompt


class KraterAdapter(HostAdapter):
    host_id = "krater"
    display_name = "Krater"

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root

    async def detect(self) -> DetectionResult:
        # Krater is package-based; always available as export/import host.
        return DetectionResult(
            host_id=self.host_id,
            available=True,
            binary=None,
            version="package-mode",
            model="inherited",
            notes=[
                "Krater uses prompt-package export/import.",
                "API adapter scaffold disabled until documented endpoints are configured.",
                "No browser-cookie extraction.",
            ],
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
        write_prompt_package(self.project_root, task)
        # Full export shape
        export_krater_package(
            self.project_root,
            RunRecord(run_id=task.run_id, goal=task.goal_summary, acceptance=task.success_criteria),
        )
        return PreparedHostTask(
            task=task,
            prompt_path=str(prompt_path),
            cwd=str(task.worktree_path or self.project_root),
            mode="prompt_file",
            session_id=f"krater_{task.run_id}",
        )

    async def execute(self, task: PreparedHostTask) -> HostResult:
        return HostResult(
            ok=True,
            session_id=task.session_id,
            used_fallback=True,
            claimed_complete=False,
            stdout=f"Krater package exported beside {task.prompt_path}",
            cost_source="unavailable",
            artifacts=[task.prompt_path] if task.prompt_path else [],
        )

    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        return await self.execute(await self.prepare(task))

    async def cancel(self, session_id: str) -> None:
        return None

    async def collect_evidence(self, session_id: str) -> HostEvidence:
        return HostEvidence(session_id=session_id, logs=["krater_package"])
