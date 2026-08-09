"""VoltAgent workflow bridge.

VoltAgent is a TypeScript framework rather than a universal coding-agent CLI.
OpenLoop therefore requires an explicit command template instead of inventing
one.  The command receives ``{prompt}``, ``{cwd}``, and ``{run_id}`` placeholders.
"""

from __future__ import annotations

import os
from pathlib import Path

from uloop.hosts.subprocess_host import SubprocessAdapter
from uloop.models import DetectionResult, HostCapabilities


class VoltAgentAdapter(SubprocessAdapter):
    host_id = "voltagent"
    display_name = "VoltAgent Workflow"

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root, command_template=os.environ.get("LOOP_VOLTAGENT_CMD"))

    async def detect(self) -> DetectionResult:
        configured = bool(self.command_template)
        return DetectionResult(
            host_id=self.host_id,
            available=configured,
            version="configured" if configured else None,
            model="inherited",
            notes=[
                (
                    "Set LOOP_VOLTAGENT_CMD to your VoltAgent workflow runner template; "
                    "OpenLoop does not assume an application-specific VoltAgent entrypoint."
                )
            ],
            error=None if configured else "LOOP_VOLTAGENT_CMD is not configured",
        )

    async def capabilities(self) -> HostCapabilities:
        configured = bool(self.command_template)
        return HostCapabilities(
            interactive=False,
            non_interactive=configured,
            headless_cli=configured,
            prompt_file=True,
            mcp=True,
            subagents=True,
            structured_events=False,
        )
