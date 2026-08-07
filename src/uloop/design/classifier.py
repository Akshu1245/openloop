"""Product / screen classification from goal text."""

from __future__ import annotations

from uloop.design.models import ProductProfile

CATEGORIES = {
    "fintech": ["payment", "bank", "wallet", "invoice", "stripe", "finance"],
    "ai_platform": ["ai", "llm", "agent", "model", "inference"],
    "devtools": ["developer", "ide", "cli", "api docs", "sdk"],
    "ecommerce": ["shop", "cart", "store", "product catalog"],
    "saas": ["dashboard", "saas", "b2b", "workspace", "admin"],
    "marketing": ["landing", "marketing", "homepage", "hero"],
    "healthcare": ["health", "clinic", "patient", "medical"],
}


def classify_product(goal: str) -> dict:
    g = goal.lower()
    scores: dict[str, int] = {}
    for cat, kws in CATEGORIES.items():
        scores[cat] = sum(1 for k in kws if k in g)
    category = max(scores, key=scores.get) if any(scores.values()) else "general"
    screens = []
    if any(k in g for k in ("landing", "homepage", "marketing")):
        screens.append("landing")
    if any(k in g for k in ("dashboard", "admin", "console")):
        screens.append("dashboard")
    if any(k in g for k in ("login", "auth", "signup")):
        screens.append("auth")
    if not screens:
        screens = ["primary"]
    profile = ProductProfile(
        category=category,
        tone=["clear", "confident"] if category != "marketing" else ["bold", "atmospheric"],
        screens=screens,
        keywords=[k for k, v in scores.items() if v],
    )
    return profile.model_dump()
