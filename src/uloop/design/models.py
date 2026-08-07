"""Design intelligence models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProductProfile(BaseModel):
    category: str = "general"
    tone: list[str] = Field(default_factory=list)
    screens: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class ReferenceScore(BaseModel):
    ref_id: str
    path: str
    score: float
    reasons: list[str] = Field(default_factory=list)
