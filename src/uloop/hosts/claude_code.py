"""Claude Code host adapter."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class ClaudeCodeAdapter(CliCodingAgentAdapter):
    host_id = "claude_code"
    display_name = "Claude Code"
    binaries: ClassVar[list[str]] = ["claude"]
    version_args: ClassVar[list[str]] = ["--version"]
    # Documented print mode varies by version; probe may disable.
    headless_template: ClassVar[list[str]] = ["-p", "Read and execute the bounded task in {prompt}. Stay within scope."]
    known_caps: ClassVar[dict] = {
        "skills": True,
        "hooks": True,
        "mcp": True,
        "session_resume": True,
        "subagents": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
