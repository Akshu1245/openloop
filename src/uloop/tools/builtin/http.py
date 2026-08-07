"""HTTP tool."""

from __future__ import annotations

import httpx

from uloop.tools.registry import register_tool


@register_tool(
    name="http_request",
    description="Perform an HTTP request",
    input_schema={
        "type": "object",
        "properties": {
            "method": {"type": "string"},
            "url": {"type": "string"},
            "body": {"type": "string"},
        },
    },
    risk_level="medium",
    requires_approval=True,
)
def http_request(method: str = "GET", url: str = "", body: str | None = None) -> dict:
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.request(method.upper(), url, content=body)
    return {"status": resp.status_code, "text": resp.text[:8000]}
