"""
Shared secret-redaction utilities.

Used by host adapters (see hosts/codex_env.py, hosts/gemini_env.py) and by
the run export/import pipeline (see portability/run_package.py).

Honesty note (per review spec item 6): this is best-effort pattern matching,
not a secret scanner with any completeness guarantee. It catches common,
recognizable secret shapes (API keys, bearer tokens, JWTs, private key
blocks, URL-embedded credentials, cookies, connection strings). It will not
catch secrets that don't match a known shape (e.g. a plain internal ID that
happens to be sensitive only in context). Callers should report what was
scanned and matched, not claim secrets are guaranteed absent.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# Filenames/patterns that should never be included in an export, regardless
# of content scanning — excluded by name alone.
SECRET_FILENAME_PATTERNS = (
    ".env",
    ".env.*",
    "*credentials*",
    "*credential*",
    "*token*",
    "*.pem",
    "*.key",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    "*.ppk",
    ".netrc",
    "*.npmrc",
    ".git-credentials",
    "known_hosts",
    "*cookies*",
    "*session*",
    "auth.json",
    "oauth_creds.json",
    "google_accounts.json",
    "*.sqlite",  # browser profile / session stores, not our state.db (excluded by path allowlist instead)
)

_SECRET_PATTERNS: list[re.Pattern[str]] = [
    # Generic key=value / key: value secrets (API keys, tokens, authorization headers)
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|secret[_-]?key|"
        r"client[_-]?secret|authorization|bearer|password|passwd|private[_-]?key)\b"
        r"\s*[:=]\s*[\"']?[A-Za-z0-9+/_\-\.=]{6,}[\"']?"
    ),
    # Bearer / Authorization header tokens standalone
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.]{10,}"),
    # Common vendor key prefixes
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"),  # OpenAI-style
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),  # Google API key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),  # GitHub tokens
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),  # Slack tokens
    # JWTs
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    # URL-embedded credentials: scheme://user:pass@host
    re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:[^\s:/@]+@[^\s/]+"),
    # Connection strings with embedded password
    re.compile(r"(?i)\b(password|pwd)\s*=\s*[^;\s]{4,}"),
    # Cookies
    re.compile(r"(?i)\bset-cookie\s*:\s*\S+"),
    # PEM-style private key blocks (multiline)
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"
        r".*?-----END (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----",
        re.DOTALL,
    ),
]


def redact_text(text: str) -> str:
    """Best-effort redaction of likely secrets in free text. See module
    docstring for the honesty caveat."""
    out = text
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def redact_json(obj: Any) -> Any:
    """Recursively redact string values in a JSON-like structure."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: redact_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_json(v) for v in obj]
    return obj


def looks_like_secret_filename(name: str) -> bool:
    """Filename-based exclusion check, independent of content scanning."""
    import fnmatch

    lower = name.lower()
    return any(fnmatch.fnmatch(lower, pat.lower()) for pat in SECRET_FILENAME_PATTERNS)


def scan_for_secrets(text: str) -> list[str]:
    """Return a list of pattern labels that matched, for reporting purposes
    (never returns the matched secret text itself)."""
    labels: list[str] = []
    names = [
        "credential_like_key_value",
        "bearer_token",
        "openai_style_key",
        "google_api_key",
        "github_token",
        "slack_token",
        "jwt",
        "url_embedded_credentials",
        "connection_string_password",
        "set_cookie_header",
        "pem_private_key_block",
    ]
    for pat, label in zip(_SECRET_PATTERNS, names, strict=True):
        if pat.search(text):
            labels.append(label)
    return labels


def is_within(child: Path, parent: Path) -> bool:
    """True if `child` (resolved) is `parent` or a descendant of `parent`
    (resolved). Used as the final containment check after any path
    normalization/extraction."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
