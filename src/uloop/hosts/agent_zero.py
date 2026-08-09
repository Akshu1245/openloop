"""Agent Zero compatibility adapter.

Agent Zero's A0 connector is intentionally treated as an interactive host until
its installed CLI proves a stable headless command.  OpenLoop never guesses a
command-line contract and silently executes it against the user's machine.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class AgentZeroAdapter(CliCodingAgentAdapter):
    host_id = "agent_zero"
    display_name = "Agent Zero"
    binaries: ClassVar[list[str]] = ["a0", "agent-zero", "agent_zero"]
    version_args: ClassVar[list[str]] = ["--version"]
    # None by default → prompt_file fallback (never guess). Override via
    # LOOP_AGENT_ZERO_CMD='a0 run --prompt {prompt} --cwd {cwd}' to enable
    # native without code change — same pattern as voltagent's LOOP_VOLTAGENT_CMD.
    headless_template = None
    known_caps: ClassVar[dict] = {
        "skills": True,
        "subagents": True,
        "mcp": True,
        "plugins": True,
        "browser": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
        import os, shlex

        cmd = os.environ.get("LOOP_AGENT_ZERO_CMD")
        if cmd:
            # Parse with shlex, keep {prompt}/{cwd}/{run_id} placeholders
            try:
                self.headless_template = shlex.split(cmd)
            except Exception:
                self.headless_template = cmd.split()
            self._headless_ok = None
            self._native_ready = None
