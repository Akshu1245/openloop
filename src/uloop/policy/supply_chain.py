"""Supply-chain and trust policy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from uloop.config import TrustedSourcesConfig
from uloop.design.sanitizer import is_malicious

SECRET_GLOBS = [
    ".env",
    ".env.*",
    "id_rsa",
    "id_ed25519",
    "*.pem",
    "credentials.json",
    ".aws/credentials",
]


@dataclass
class PolicyEngine:
    trusted: TrustedSourcesConfig = field(default_factory=TrustedSourcesConfig)

    def is_secret_path(self, path: str | Path) -> bool:
        p = str(path).replace("\\", "/").lower()
        for blocked in self.trusted.secret_path_blocklist:
            if blocked.lower().replace("\\", "/") in p:
                return True
        name = Path(path).name.lower()
        return name in {".env", "credentials.json", "id_rsa", "id_ed25519"} or name.endswith(".pem")

    def allow_url(self, url: str) -> bool:
        return any(url.startswith(a) for a in self.trusted.allowlists)

    def classify_command_risk(self, command: str) -> str:
        c = command.lower()
        if any(x in c for x in ("rm -rf", "format ", "del /f", "drop table", "kubectl delete")):
            return "critical"
        if any(x in c for x in ("pip install", "npm install", "pnpm add", "curl ", "wget ")):
            return "high"
        if any(x in c for x in ("git push", "gh pr merge", "docker push", "terraform apply")):
            return "high"
        if any(x in c for x in ("pytest", "npm test", "ruff", "mypy")):
            return "low"
        return "medium"

    def inspect_markdown(self, text: str) -> dict:
        return {
            "malicious": is_malicious(text),
            "has_shell_fence": bool(re.search(r"```(?:bash|sh|powershell)", text, re.IGNORECASE)),
            "trust": "untrusted_data",
        }

    def redact_env(self, env: dict[str, str]) -> dict[str, str]:
        redacted = {}
        for k, v in env.items():
            if any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")):
                redacted[k] = "***REDACTED***"
            else:
                redacted[k] = v
        return redacted

    def plugin_trust(self, name: str, declared_trusted: bool = False) -> str:
        if declared_trusted:
            return "trusted"
        return "untrusted_requires_approval"
