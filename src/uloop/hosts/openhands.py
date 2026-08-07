"""OpenHands host adapter."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class OpenHandsAdapter(CliCodingAgentAdapter):
    host_id = "openhands"
    display_name = "OpenHands"
    binaries: ClassVar[list[str]] = ["openhands", "opendevin"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template = None  # often server-based; prefer prompt-file unless probed
    known_caps: ClassVar[dict] = {
        "browser": True,
        "mcp": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
