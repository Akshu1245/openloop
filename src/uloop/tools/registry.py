"""Tool / plugin registry with trust gates."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from uloop.policy.supply_chain import PolicyEngine
from uloop.tools.base import Tool, ToolSpec


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.policy = PolicyEngine()

    def register(self, spec: ToolSpec, fn: Callable[..., Any], *, trusted: bool = True) -> None:
        trust = self.policy.plugin_trust(spec.name, declared_trusted=trusted)
        if trust != "trusted":
            spec.requires_approval = True
            spec.available = True
        spec.implementation = fn.__module__ + "." + fn.__name__
        self._tools[spec.name] = Tool(spec, fn)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def list(self) -> list[ToolSpec]:
        return [t.spec for t in self._tools.values()]

    def call(self, name: str, approved: bool = False, **kwargs: Any) -> Any:
        tool = self._tools[name]
        if tool.spec.requires_approval and not approved:
            raise PermissionError(f"Tool {name} requires approval")
        return tool(**kwargs)


_GLOBAL = ToolRegistry()


def get_registry() -> ToolRegistry:
    return _GLOBAL


def register_tool(
    name: str,
    description: str,
    *,
    input_schema: dict | None = None,
    risk_level: str = "medium",
    requires_approval: bool = False,
    trusted: bool = True,
    version: str = "1.0.0",
):
    def deco(fn: Callable[..., Any]):
        spec = ToolSpec(
            name=name,
            description=description,
            input_schema=input_schema or {},
            risk_level=risk_level,
            requires_approval=requires_approval,
            version=version,
        )
        get_registry().register(spec, fn, trusted=trusted)
        return fn

    return deco
