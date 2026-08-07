"""OpenCode host adapter."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class OpenCodeAdapter(CliCodingAgentAdapter):
    host_id = "opencode"
    display_name = "OpenCode"
    binaries: ClassVar[list[str]] = ["opencode"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template: ClassVar[list[str]] = ["run", "Read and execute the bounded task in {prompt}. Stay within scope."]
    known_caps: ClassVar[dict] = {
        "mcp": True,
        "plugins": True,
        "session_resume": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
