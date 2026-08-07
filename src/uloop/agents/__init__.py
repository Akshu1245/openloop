"""Editable agent-role definitions for Open Loop orchestration."""

from uloop.agents.loader import AgentRegistry, load_agent_registry
from uloop.agents.models import AgentDefinition

__all__ = ["AgentDefinition", "AgentRegistry", "load_agent_registry"]
