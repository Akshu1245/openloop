"""Score catalogue references against a product profile."""

from __future__ import annotations

from pathlib import Path

from uloop.design.catalog import list_references
from uloop.design.models import ReferenceScore
from uloop.design.sanitizer import sanitize_markdown


def score_references(project_root: Path, profile: dict, limit: int = 3) -> list[ReferenceScore]:
    refs = list_references(project_root)
    scored: list[ReferenceScore] = []
    cat = (profile.get("category") or "").lower()
    screens = " ".join(profile.get("screens") or [])
    for path in refs:
        text = sanitize_markdown(path.read_text(encoding="utf-8", errors="replace")).lower()
        score = 0.1
        reasons: list[str] = []
        if cat and cat.replace("_", " ") in text:
            score += 0.4
            reasons.append("category_keyword")
        if "landing" in screens and "hero" in text:
            score += 0.2
            reasons.append("hero_layout")
        if "color" in text:
            score += 0.1
            reasons.append("has_color_system")
        if "typography" in text:
            score += 0.1
            reasons.append("has_typography")
        if "don't" in text or "do not" in text:
            score += 0.1
            reasons.append("has_guardrails")
        scored.append(
            ReferenceScore(
                ref_id=path.parent.name,
                path=str(path),
                score=min(1.0, score),
                reasons=reasons,
            )
        )
    scored.sort(key=lambda r: r.score, reverse=True)
    return scored[:limit]
