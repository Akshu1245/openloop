from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class AgentDefinition(BaseModel):
    name: str
    purpose: str
    system_prompt: str
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    forbidden_actions: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)
    verification: list[str] = Field(default_factory=list)
    handoff_targets: list[str] = Field(default_factory=list)
    maximum_iterations: int = Field(default=3, ge=1, le=20)
    source_path: Path | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        normalized = value.strip().lower().replace(" ", "_").replace("-", "_")
        if not normalized or not normalized.replace("_", "").isalnum():
            raise ValueError("agent name must contain only letters, digits, underscores, or hyphens")
        return normalized
