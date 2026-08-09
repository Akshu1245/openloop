from __future__ import annotations

import shutil
from typing import Literal

from pydantic import BaseModel, Field


class IntegrationDefinition(BaseModel):
    name: str
    category: Literal["orchestration", "research", "quality", "security", "local-model", "protocol"]
    purpose: str
    command: str | None = None
    official_url: str
    required: bool = False
    status: Literal[
        "available", "not_installed", "adapter_planned", "adapter_ready", "native"
    ] = "adapter_planned"
    notes: list[str] = Field(default_factory=list)


def integration_catalog() -> list[IntegrationDefinition]:
    definitions = [
        IntegrationDefinition(name="OpenLoop native graph", category="orchestration", purpose="Durable task graphs, jobs, permissions, checkpoints, and host-neutral scheduling.", official_url="https://github.com/Akshu1245/openloop", required=True, status="native"),
        IntegrationDefinition(name="Agent Zero", category="orchestration", purpose="Optional general-agent runtime reachable through OpenLoop's conservative Agent Zero adapter.", command="a0", official_url="https://github.com/agent0ai/agent-zero", status="adapter_ready", notes=["No Agent Zero source is vendored; unknown headless invocation falls back to a bounded prompt file."]),
        IntegrationDefinition(name="Hermes Agent", category="orchestration", purpose="Optional self-improving agent runtime; OpenLoop remains the verification and promotion authority.", command="hermes", official_url="https://github.com/NousResearch/hermes-agent", status="adapter_ready", notes=["Skills/memory remain runtime-owned; OpenLoop gates cross-run promotion independently."]),
        IntegrationDefinition(name="OpenClaw", category="orchestration", purpose="Optional local-first agent gateway compatibility target with an explicit trust boundary.", command="openclaw", official_url="https://github.com/openclaw/openclaw", status="adapter_ready", notes=["Installation never grants plugin execution automatically."]),
        IntegrationDefinition(name="VoltAgent", category="orchestration", purpose="Optional typed agent/workflow runtime behind an operator-supplied LOOP_VOLTAGENT_CMD bridge.", official_url="https://github.com/VoltAgent/voltagent", status="adapter_ready", notes=["VoltAgent applications choose their own entrypoint; OpenLoop therefore requires an explicit command template."]),
        IntegrationDefinition(name="Microsoft Agent Framework", category="orchestration", purpose="Optional workflow/A2A interoperability adapter; never required by the core.", official_url="https://learn.microsoft.com/agent-framework/", notes=["Optional compatibility layer; keep core provider-neutral."]),
        IntegrationDefinition(name="SearXNG", category="research", purpose="Self-hosted metasearch JSON API for source-grounded research.", command="searxng-run", official_url="https://docs.searxng.org/dev/search_api.html"),
        IntegrationDefinition(name="Lighthouse", category="quality", purpose="Performance, accessibility, best-practice, and SEO audits.", command="lighthouse", official_url="https://developer.chrome.com/docs/lighthouse/"),
        IntegrationDefinition(name="Playwright", category="quality", purpose="Cross-browser functional testing and screenshots.", command="playwright", official_url="https://playwright.dev/"),
        IntegrationDefinition(name="axe-core", category="quality", purpose="Automated accessibility rules usable through browser tests.", official_url="https://github.com/dequelabs/axe-core"),
        IntegrationDefinition(name="Gitleaks", category="security", purpose="Secret detection in repositories and diffs.", command="gitleaks", official_url="https://github.com/gitleaks/gitleaks"),
        IntegrationDefinition(name="Semgrep", category="security", purpose="Static analysis with normalized JSON findings.", command="semgrep", official_url="https://semgrep.dev/docs/"),
        IntegrationDefinition(name="Trivy", category="security", purpose="Dependency, filesystem, container, and IaC vulnerability scanning.", command="trivy", official_url="https://trivy.dev/"),
        IntegrationDefinition(name="Syft", category="security", purpose="Software bill of materials generation.", command="syft", official_url="https://github.com/anchore/syft"),
        IntegrationDefinition(name="OSV-Scanner", category="security", purpose="Open-source dependency vulnerability scanning.", command="osv-scanner", official_url="https://google.github.io/osv-scanner/"),
        IntegrationDefinition(name="Ollama", category="local-model", purpose="Optional local-model host while preserving the host adapter contract.", command="ollama", official_url="https://ollama.com/"),
        IntegrationDefinition(name="MCP", category="protocol", purpose="Tool and context interoperability through explicit, permissioned adapters.", official_url="https://modelcontextprotocol.io/"),
        IntegrationDefinition(name="A2A", category="protocol", purpose="Future agent-to-agent interoperability without coupling internal job models.", official_url="https://a2a-protocol.org/"),
    ]
    for definition in definitions:
        if definition.status == "native":
            continue
        if definition.command and shutil.which(definition.command):
            definition.status = "available"
        elif definition.command:
            definition.status = "not_installed"
    return definitions
