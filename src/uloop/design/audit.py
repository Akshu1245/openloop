"""Audit implementation against compiled design system."""

from __future__ import annotations

import json
from pathlib import Path


def audit_design(project_root: Path) -> dict:
    di = project_root / ".design-intelligence"
    findings: list[str] = []
    if not (project_root / "DESIGN.md").exists():
        findings.append("missing_DESIGN.md")
    if not di.exists():
        findings.append("missing_design_intelligence_dir")
    else:
        for req in (
            "PRODUCT_PROFILE.json",
            "GENERATED_DESIGN.md",
            "DESIGN_DECISIONS.md",
            "DESIGN_AUDIT.json",
        ):
            if not (di / req).exists():
                findings.append(f"missing:{req}")
    result = {
        "ok": not findings,
        "findings": findings,
        "screenshots": {"available": False, "reason": "Playwright/browser not probed in audit-only mode"},
    }
    if di.exists():
        (di / "DESIGN_AUDIT.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
