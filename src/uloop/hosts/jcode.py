"""JCode host adapter — capability-probed, ambiguity-aware."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from uloop.hosts.cli_agent import CliCodingAgentAdapter
from uloop.hosts.util import run_cmd, which
from uloop.models import DetectionResult, HostCapabilities


class JCodeAdapter(CliCodingAgentAdapter):
    host_id = "jcode"
    display_name = "JCode"
    binaries: ClassVar[list[str]] = ["jcode"]
    version_args: ClassVar[list[str]] = ["--version"]
    headless_template = None  # only enable after probe
    known_caps: ClassVar[dict] = {}

    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root)
        self._impl_notes: list[str] = []

    async def detect(self) -> DetectionResult:
        matches = [b for b in ("jcode", "j-code", "jcode-cli") if which(b)]
        ambiguity: list[str] = []
        if len(matches) > 1:
            ambiguity.append(f"Multiple jcode-like binaries: {matches}")
        if not matches:
            return DetectionResult(
                host_id=self.host_id,
                available=False,
                error="jcode binary not found",
                ambiguity=ambiguity,
            )
        self.binaries = [matches[0]]
        result = await super().detect()
        result.ambiguity = ambiguity
        # Probe subcommands without assuming feature parity
        if result.binary:
            for sub in ("skills", "mcp", "session", "swarm", "memory", "help"):
                code, out, err = await run_cmd([result.binary, sub, "--help"], timeout=10)
                text = (out + err).lower()
                if code == 0 and "unknown" not in text and "not found" not in text:
                    self._impl_notes.append(f"supports:{sub}")
                    if sub == "skills":
                        self.known_caps["skills"] = True
                    if sub == "mcp":
                        self.known_caps["mcp"] = True
                    if sub == "session":
                        self.known_caps["session_resume"] = True
                    if sub == "swarm":
                        self.known_caps["subagents"] = True
            # Try to find a headless invoke
            code, out, err = await run_cmd([result.binary, "--help"], timeout=10)
            help_text = (out + err).lower()
            if " -p " in f" {help_text} " or "--print" in help_text:
                self.headless_template = [
                    "-p",
                    "Read and execute the bounded task in {prompt}. Stay within scope.",
                ]
                self._headless_ok = True
            elif "exec" in help_text:
                self.headless_template = [
                    "exec",
                    "Read and execute the bounded task in {prompt}. Stay within scope.",
                ]
                self._headless_ok = True
            else:
                self.headless_template = None
                self._headless_ok = False
                result.notes.append("JCode headless invoke not confirmed; prompt-file fallback.")
        result.notes.extend(self._impl_notes)
        result.model = "inherited"
        return result

    async def capabilities(self) -> HostCapabilities:
        return await super().capabilities()
