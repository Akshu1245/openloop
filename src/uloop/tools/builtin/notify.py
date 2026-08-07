"""Notification webhook tool."""

from __future__ import annotations

import httpx

from uloop.tools.registry import register_tool


@register_tool(
    name="notify",
    description="POST a JSON notification to a webhook",
    input_schema={
        "type": "object",
        "properties": {"webhook": {"type": "string"}, "message": {"type": "string"}},
    },
    risk_level="high",
    requires_approval=True,
)
def notify(webhook: str, message: str) -> dict:
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(webhook, json={"message": message, "source": "universal-loop"})
    return {"status": resp.status_code}
