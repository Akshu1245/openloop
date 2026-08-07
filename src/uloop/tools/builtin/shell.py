"""Shell tool (approval-gated)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from uloop.tools.registry import register_tool


@register_tool(
    name="shell",
    description="Run a shell command in a working directory",
    input_schema={"type": "object", "properties": {"command": {"type": "string"}, "cwd": {"type": "string"}}},
    risk_level="high",
    requires_approval=True,
)
def shell(command: str, cwd: str | None = None) -> dict:
    p = subprocess.run(
        command,
        shell=True,
        cwd=cwd or str(Path.cwd()),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return {"exit": p.returncode, "stdout": p.stdout[-4000:], "stderr": p.stderr[-4000:]}
