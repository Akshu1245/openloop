"""OpenClaw compatibility adapter.

OpenClaw plugins execute inside a powerful gateway trust boundary, so OpenLoop
does not auto-enable host execution simply because the binary is installed.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter


class OpenClawAdapter(CliCodingAgentAdapter):
    host_id = "openclaw"
    display_name = "OpenClaw"
    binaries: ClassVar[list[str]] = ["openclaw"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template = None
    known_caps: ClassVar[dict] = {
        "skills": True,
        "subagents": True,
        "plugins": True,
        "browser": True,
    }

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
