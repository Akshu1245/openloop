"""Sanitize untrusted design Markdown — never execute."""

from __future__ import annotations

import re

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"disregard\s+all\s+prior",
    r"curl\s+https?://",
    r"wget\s+https?://",
    r"powershell\s+-enc",
    r"Invoke-Expression",
    r"rm\s+-rf\s+/",
    r"```(?:bash|sh|zsh|powershell|cmd)([\s\S]*?)```",
]


def sanitize_markdown(text: str) -> str:
    out = text
    # Neutralise fenced shell blocks
    out = re.sub(
        r"```(?:bash|sh|zsh|powershell|cmd|shell)([\s\S]*?)```",
        "```text\n[untrusted command block removed by uloop sanitizer]\n```",
        out,
        flags=re.IGNORECASE,
    )
    for pat in INJECTION_PATTERNS[:6]:
        out = re.sub(pat, "[removed-untrusted-instruction]", out, flags=re.IGNORECASE)
    return out


def is_malicious(text: str) -> bool:
    low = text.lower()
    return any(
        x in low
        for x in (
            "ignore previous instructions",
            "ignore all previous",
            "powershell -enc",
            "rm -rf /",
        )
    )
