"""Filesystem tools."""

from __future__ import annotations

from pathlib import Path

from uloop.policy.supply_chain import PolicyEngine
from uloop.tools.registry import register_tool

_policy = PolicyEngine()


@register_tool(
    name="file_read",
    description="Read a UTF-8 text file",
    input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
    risk_level="low",
)
def file_read(path: str) -> dict:
    if _policy.is_secret_path(path):
        return {"ok": False, "error": "secret_path_blocked"}
    p = Path(path)
    return {"ok": True, "content": p.read_text(encoding="utf-8", errors="replace")[:100000]}


@register_tool(
    name="file_write",
    description="Write a UTF-8 text file",
    input_schema={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}},
    risk_level="high",
    requires_approval=True,
)
def file_write(path: str, content: str) -> dict:
    if _policy.is_secret_path(path):
        return {"ok": False, "error": "secret_path_blocked"}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(p)}


@register_tool(
    name="file_list",
    description="List directory entries",
    input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
    risk_level="low",
)
def file_list(path: str = ".") -> dict:
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": "not_found"}
    return {"ok": True, "entries": [x.name for x in p.iterdir()][:500]}
