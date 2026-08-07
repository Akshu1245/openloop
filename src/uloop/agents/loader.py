from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from uloop.agents.models import AgentDefinition


class AgentRegistry:
    def __init__(self, agents: list[AgentDefinition]) -> None:
        self._agents = {agent.name: agent for agent in agents}

    def list(self) -> list[AgentDefinition]:
        return sorted(self._agents.values(), key=lambda agent: agent.name)

    def get(self, name: str) -> AgentDefinition:
        key = name.strip().lower().replace("-", "_").replace(" ", "_")
        try:
            return self._agents[key]
        except KeyError as exc:
            raise KeyError(f"unknown agent role: {name}") from exc


def _parse_agent(path: Path) -> AgentDefinition:
    text = path.read_text(encoding="utf-8-sig")
    if not text.startswith("---"):
        raise ValueError(f"{path}: missing YAML front matter")
    parts = text.split("---", 2)
    if len(parts) != 3:
        raise ValueError(f"{path}: invalid YAML front matter")
    metadata = yaml.safe_load(parts[1]) or {}
    metadata["system_prompt"] = parts[2].strip()
    metadata["source_path"] = path
    return AgentDefinition.model_validate(metadata)


def bundled_agents_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "agent_defs"


def ensure_project_agents(project_root: Path) -> Path:
    destination = project_root / ".loop" / "agents"
    destination.mkdir(parents=True, exist_ok=True)
    for source in bundled_agents_dir().glob("*.md"):
        target = destination / source.name
        if not target.exists():
            shutil.copy2(source, target)
    return destination


def load_agent_registry(project_root: Path) -> AgentRegistry:
    agent_dir = ensure_project_agents(project_root)
    agents: list[AgentDefinition] = []
    errors: list[str] = []
    for path in sorted(agent_dir.glob("*.md")):
        try:
            agents.append(_parse_agent(path))
        except Exception as exc:  # noqa: BLE001 -- preserve other valid roles
            errors.append(str(exc))
    if errors:
        raise ValueError("invalid agent definitions:\n" + "\n".join(errors))
    return AgentRegistry(agents)
