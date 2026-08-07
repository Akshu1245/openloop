"""Tool base types."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field


class ToolSpec(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = "medium"  # low|medium|high|critical
    requires_approval: bool = False
    available: bool = True
    version: str = "1.0.0"
    implementation: str = ""


class Tool:
    def __init__(self, spec: ToolSpec, fn: Callable[..., Any]) -> None:
        self.spec = spec
        self.fn = fn

    def __call__(self, **kwargs: Any) -> Any:
        return self.fn(**kwargs)
