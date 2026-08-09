"""Hermes Agent compatibility adapter with conservative invocation semantics."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class HermesAdapter(CliCodingAgentAdapter):
    host_id = "hermes"
    display_name = "Hermes Agent"
    binaries: ClassVar[list[str]] = ["hermes"]
    version_args: ClassVar[list[str]] = ["--version"]
    # Hermes evolves quickly. Until a particular installed version exposes and
    # confirms a non-interactive flag, hand it OpenLoop's bounded prompt file.
    headless_template = None
    known_caps: ClassVar[dict] = {
        "skills": True,
        "subagents": True,
        "mcp": True,
        "plugins": True,
        "session_resume": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
