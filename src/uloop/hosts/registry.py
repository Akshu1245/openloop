"""Host adapter registry and auto-detection."""

from __future__ import annotations

import os
from pathlib import Path

from uloop.hosts.acp import ACPAdapter
from uloop.hosts.agent_zero import AgentZeroAdapter
from uloop.hosts.aider import AiderAdapter
from uloop.hosts.base import HostAdapter
from uloop.hosts.claude_code import ClaudeCodeAdapter
from uloop.hosts.codex import CodexAdapter
from uloop.hosts.gemini import GeminiAdapter
from uloop.hosts.goose import GooseAdapter
from uloop.hosts.hermes import HermesAdapter
from uloop.hosts.jcode import JCodeAdapter
from uloop.hosts.krater import KraterAdapter
from uloop.hosts.mcp_host import MCPHostAdapter
from uloop.hosts.openclaw import OpenClawAdapter
from uloop.hosts.opencode import OpenCodeAdapter
from uloop.hosts.openhands import OpenHandsAdapter
from uloop.hosts.prompt_file import PromptFileAdapter
from uloop.hosts.subprocess_host import SubprocessAdapter
from uloop.hosts.voltagent import VoltAgentAdapter
from uloop.models import DetectionResult, HostCapabilities


def build_adapters(project_root: Path) -> dict[str, HostAdapter]:
    subprocess_cmd = os.environ.get("LOOP_SUBPROCESS_CMD")
    return {
        "prompt_file": PromptFileAdapter(project_root),
        "subprocess": SubprocessAdapter(project_root, command_template=subprocess_cmd),
        "claude_code": ClaudeCodeAdapter(project_root),
        "codex": CodexAdapter(project_root),
        "gemini": GeminiAdapter(project_root),
        "opencode": OpenCodeAdapter(project_root),
        "jcode": JCodeAdapter(project_root),
        "krater": KraterAdapter(project_root),
        "goose": GooseAdapter(project_root),
        "aider": AiderAdapter(project_root),
        "openhands": OpenHandsAdapter(project_root),
        "agent_zero": AgentZeroAdapter(project_root),
        "hermes": HermesAdapter(project_root),
        "openclaw": OpenClawAdapter(project_root),
        "voltagent": VoltAgentAdapter(project_root),
        "acp": ACPAdapter(project_root),
        "mcp": MCPHostAdapter(project_root),
    }


async def detect_all(project_root: Path) -> list[tuple[DetectionResult, HostCapabilities]]:
    adapters = build_adapters(project_root)
    results: list[tuple[DetectionResult, HostCapabilities]] = []
    for adapter in adapters.values():
        det = await adapter.detect()
        caps = await adapter.capabilities()
        results.append((det, caps))
    return results


async def select_host(
    project_root: Path,
    preferred: str = "auto",
    preferred_order: list[str] | None = None,
) -> tuple[HostAdapter, DetectionResult, HostCapabilities]:
    adapters = build_adapters(project_root)
    order = preferred_order or [
        "claude_code",
        "codex",
        "gemini",
        "opencode",
        "jcode",
        "goose",
        "aider",
        "openhands",
        "agent_zero",
        "hermes",
        "openclaw",
        "voltagent",
        "subprocess",
        "prompt_file",
    ]

    if preferred != "auto":
        if preferred not in adapters:
            raise KeyError(f"Unknown host: {preferred}")
        adapter = adapters[preferred]
        det = await adapter.detect()
        caps = await adapter.capabilities()
        if not det.available and preferred not in ("prompt_file", "subprocess", "mcp"):
            # Fall back rather than fail hard
            fb = adapters["prompt_file"]
            return fb, await fb.detect(), await fb.capabilities()
        return adapter, det, caps

    for host_id in order:
        adapter = adapters[host_id]
        det = await adapter.detect()
        if det.available:
            # Prefer hosts that can do something; prompt_file always last in order
            caps = await adapter.capabilities()
            if host_id == "prompt_file":
                return adapter, det, caps
            # Prefer native if headless OR at least interactive with prompt_file
            return adapter, det, caps

    fb = adapters["prompt_file"]
    return fb, await fb.detect(), await fb.capabilities()
