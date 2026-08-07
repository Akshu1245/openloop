"""Aider host adapter."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class AiderAdapter(CliCodingAgentAdapter):
    host_id = "aider"
    display_name = "Aider"
    binaries: ClassVar[list[str]] = ["aider"]
    version_args: ClassVar[list[str]] = ["--version"]
    # Aider commonly supports --message; still probed.
    headless_template: ClassVar[list[str]] = ["--message", "Read and execute the bounded task in {prompt}. Stay within scope.", "--yes"]
    known_caps: ClassVar[dict] = {
        "session_resume": False,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
