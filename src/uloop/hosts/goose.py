"""Goose host adapter."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class GooseAdapter(CliCodingAgentAdapter):
    host_id = "goose"
    display_name = "Goose"
    binaries: ClassVar[list[str]] = ["goose"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template: ClassVar[list[str]] = ["run", "--text", "Read and execute the bounded task in {prompt}."]
    known_caps: ClassVar[dict] = {
        "mcp": True,
        "session_resume": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
