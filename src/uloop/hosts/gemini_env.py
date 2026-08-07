"""Gemini CLI / Antigravity environment preflight and diagnostics."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from uloop.hosts.codex_env import redact_secrets, write_host_evidence
from uloop.hosts.util import run_cmd, version_from_output, which

BINARIES = ("gemini", "antigravity")
PROBE_PROMPT = "Reply with exactly: LOOP_PROBE_OK"
AUTH_FAIL_HINTS = (
    "not authenticated",
    "please login",
    "please log in",
    "unauthorized",
    "unauthenticated",
    "auth required",
    "authentication required",
    "no credentials",
    "login required",
    "re-authenticate",
    "invalid credentials",
    "error authenticating",
    "ineligible",
    "no longer supported",
    "migrate to the antigravity",
    "set an auth method",
    "auth method in your",
    "gemini_api_key",
    "google_genai_use_vertexai",
    "google_genai_use_gca",
    "401",
    "403",
)
QUOTA_HINTS = (
    "quota",
    "rate limit",
    "rate-limit",
    "resource exhausted",
    "too many requests",
    "429",
    "billing",
    "usage limit",
    "exceeded",
)


@dataclass
class GeminiEnvReport:
    binary: str | None = None
    version: str | None = None
    binary_available: bool = False
    help_ok: bool = False
    headless_syntax: str | None = None
    headless_command_available: bool = False
    headless_probe_ok: bool = False
    authentication_valid: bool | None = None
    environment_valid: bool = False
    native_execution_ready: bool = False
    fallback_only: bool = True
    reason: str | None = None
    recommended_action: str | None = None
    config_paths: list[str] = field(default_factory=list)
    probes: dict[str, Any] = field(default_factory=dict)
    model: str | None = "inherited"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def preflight_fields(self) -> dict[str, Any]:
        return {
            "binary_available": self.binary_available,
            "headless_command_available": self.headless_command_available,
            "environment_valid": self.environment_valid,
            "authentication_valid": self.authentication_valid,
            "native_execution_ready": self.native_execution_ready,
            "headless_probe_ok": self.headless_probe_ok,
            "headless_syntax": self.headless_syntax,
            "reason": self.reason,
        }


def gemini_home() -> Path:
    return Path(os.environ.get("GEMINI_HOME") or (Path.home() / ".gemini"))


def oauth_creds_path() -> Path:
    return gemini_home() / "oauth_creds.json"


def google_accounts_path() -> Path:
    return gemini_home() / "google_accounts.json"


def settings_path() -> Path:
    return gemini_home() / "settings.json"


def native_disabled_by_config() -> bool:
    """Honor explicit disable switches (env or settings)."""
    flag = (os.environ.get("LOOP_GEMINI_NATIVE") or os.environ.get("ULOOP_GEMINI_NATIVE") or "").strip().lower()
    if flag in {"0", "false", "no", "off", "disable", "disabled"}:
        return True
    settings = settings_path()
    if settings.is_file():
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return False
        if isinstance(data, dict):
            for key in ("loopNativeDisabled", "disableNativeLoop", "native_execution"):
                val = data.get(key)
                if val is False or (isinstance(val, str) and val.lower() in {"off", "disabled", "false"}):
                    return True
    return False


def auth_status() -> bool | None:
    """
    Presence-only auth check. Never returns secret values.
    True = material appears present; False = clearly missing; None = indeterminate.
    """
    if any(os.environ.get(k) for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY")):
        return True
    oauth = oauth_creds_path()
    accounts = google_accounts_path()
    if oauth.is_file():
        try:
            raw = oauth.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
        except Exception:  # noqa: BLE001
            return None
        if isinstance(data, dict) and any(
            isinstance(data.get(k), str) and str(data.get(k)).strip()
            for k in ("access_token", "refresh_token", "token", "id_token")
        ):
            return True
        return bool(isinstance(data, dict) and data)
    if accounts.is_file():
        try:
            data = json.loads(accounts.read_text(encoding="utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            return None
        if data:
            return True
    return False


def read_configured_model() -> str | None:
    settings = settings_path()
    if not settings.is_file():
        return None
    try:
        data = json.loads(settings.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    for key in ("model", "selectedModel", "defaultModel"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def classify_cli_error(text: str) -> str | None:
    lower = (text or "").lower()
    if any(h in lower for h in AUTH_FAIL_HINTS):
        return "authentication_required"
    if any(h in lower for h in QUOTA_HINTS):
        return "quota_exhausted"
    if "unknown option" in lower or "unexpected argument" in lower or "invalid option" in lower:
        return "unsupported_cli_version"
    return None


_RETRY_AFTER_RE = re.compile(
    r"retry[\s_-]?after[:\s]+([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+-]+|[0-9]+\s*(?:s|sec|seconds|m|min|minutes|h|hours))",
    re.IGNORECASE,
)


def parse_retry_after(text: str) -> str | None:
    """Best-effort extraction of a retry-after hint from CLI output. [Guessing] format."""
    match = _RETRY_AFTER_RE.search(text or "")
    if not match:
        return None
    return match.group(1)


def parse_headless_syntax(help_text: str) -> dict[str, Any]:
    """Detect documented non-interactive flags from --help (do not invent flags)."""
    lower = help_text.lower()
    has_p = bool(
        re.search(
            r"(?:^|\s)-p,\s*--prompt\b|--prompt\b|/\s*-p\b",
            help_text,
            re.IGNORECASE,
        )
    ) or ("-p" in lower and "non-interactive" in lower)
    has_prompt_long = "--prompt" in lower
    has_noninteractive = "non-interactive" in lower or "headless" in lower
    has_approval = "--approval-mode" in lower
    has_yolo = "-y" in lower or "--yolo" in lower
    has_output = "--output-format" in lower or "-o," in lower
    has_skip_trust = "--skip-trust" in lower
    syntax = None
    if has_p or has_prompt_long:
        syntax = "-p/--prompt"
    return {
        "has_prompt_flag": bool(has_p or has_prompt_long),
        "documents_non_interactive": has_noninteractive,
        "has_approval_mode": has_approval,
        "has_yolo": has_yolo,
        "has_output_format": has_output,
        "has_skip_trust": has_skip_trust,
        "syntax": syntax,
        "headless_command_available": bool(
            (has_p or has_prompt_long) and (has_noninteractive or has_p or has_prompt_long)
        ),
    }


def build_headless_command(
    binary: str,
    prompt: str,
    *,
    help_meta: dict[str, Any] | None = None,
    approval_mode: str | None = "auto_edit",
    for_probe: bool = False,
) -> list[str]:
    """Build a command using only flags confirmed by help metadata."""
    meta = help_meta or {}
    cmd = [binary]
    if meta.get("has_skip_trust", True):
        # Documented flag; avoids trust-gate overriding approval-mode in fresh worktrees.
        cmd.append("--skip-trust")
    if meta.get("has_prompt_flag", True):
        cmd.extend(["-p", prompt])
    mode = "plan" if for_probe else approval_mode
    if mode and meta.get("has_approval_mode", True):
        # Prefer documented approval-mode over yolo for safety
        cmd.extend(["--approval-mode", mode])
    if meta.get("has_output_format", True):
        cmd.extend(["--output-format", "text"])
    return cmd


def gemini_subprocess_env() -> dict[str, str]:
    """
    Inherit process environment so Gemini can reuse existing auth/model,
    without injecting OpenAI/Anthropic/Groq credentials.
    """
    env = os.environ.copy()
    # Never inject external provider keys for Gemini runs
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY"):
        # Leave as-is if already present (user shell), but do not require them.
        # Strip only empty placeholders that could confuse diagnostics.
        if k in env and not str(env.get(k) or "").strip():
            env.pop(k, None)
    env.setdefault("CI", "1")  # favor non-interactive behavior when supported
    return env


async def probe_gemini_binary() -> dict[str, Any]:
    result: dict[str, Any] = {
        "binary": None,
        "binary_available": False,
        "version": None,
        "help_ok": False,
        "help_excerpt": "",
        "headless_command_available": False,
        "headless_syntax": None,
        "help_meta": {},
        "version_exit": None,
        "help_exit": None,
    }
    binary = None
    for name in BINARIES:
        binary = which(name)
        if binary:
            break
    if not binary:
        return result
    result["binary"] = binary
    result["binary_available"] = True
    vcode, vout, verr = await run_cmd([binary, "--version"], timeout=45)
    result["version_exit"] = vcode
    result["version"] = version_from_output(vout or verr) or (
        (vout or verr).strip().splitlines()[0] if (vout or verr).strip() else None
    )
    hcode, hout, herr = await run_cmd([binary, "--help"], timeout=60)
    result["help_exit"] = hcode
    help_text = hout + "\n" + herr
    result["help_ok"] = hcode == 0
    result["help_excerpt"] = redact_secrets(help_text[:800])
    meta = parse_headless_syntax(help_text)
    result["help_meta"] = meta
    result["headless_command_available"] = bool(meta.get("headless_command_available")) and hcode == 0
    result["headless_syntax"] = meta.get("syntax")
    return result


async def probe_headless_invocation(
    binary: str,
    *,
    help_meta: dict[str, Any] | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """
    Real headless probe using documented flags only.
    Uses --approval-mode plan (read-only) when available to avoid writes.
    """
    cmd = build_headless_command(
        binary,
        PROBE_PROMPT,
        help_meta=help_meta,
        for_probe=True,
    )
    code, out, err = await run_cmd(cmd, env=gemini_subprocess_env(), timeout=timeout)
    combined = f"{out}\n{err}"
    classified = classify_cli_error(combined)
    ok = code == 0 and classified is None
    return {
        "command": cmd,
        "exit_code": code,
        "ok": ok,
        "classified_error": classified,
        "stdout_excerpt": redact_secrets((out or "")[:500]),
        "stderr_excerpt": redact_secrets((err or "")[:500]),
    }


async def diagnose_gemini(*, deep: bool = True, live_probe: bool | None = None) -> GeminiEnvReport:
    report = GeminiEnvReport()
    home = gemini_home()
    report.config_paths = [
        str(home),
        str(settings_path()),
        str(oauth_creds_path()),
        str(google_accounts_path()),
    ]
    report.model = read_configured_model() or "inherited"

    probe = await probe_gemini_binary()
    report.probes["binary"] = probe
    report.binary = probe.get("binary")
    report.version = probe.get("version")
    report.binary_available = bool(probe.get("binary_available"))
    report.help_ok = bool(probe.get("help_ok"))
    report.headless_command_available = bool(probe.get("headless_command_available"))
    report.headless_syntax = probe.get("headless_syntax")

    report.authentication_valid = auth_status()
    disabled = native_disabled_by_config()
    report.probes["native_disabled_by_config"] = disabled
    report.probes["configured_model"] = report.model

    do_live = live_probe if live_probe is not None else deep
    # Always attempt a live probe when requested — even if local auth files look present.
    # Local oauth presence is not sufficient (e.g. ineligible Gemini Code Assist tiers).
    if do_live and report.binary_available and report.headless_command_available and not disabled:
        live = await probe_headless_invocation(
            report.binary,  # type: ignore[arg-type]
            help_meta=probe.get("help_meta") or {},
        )
        report.probes["headless_live"] = live
        report.headless_probe_ok = bool(live.get("ok"))
        if live.get("classified_error"):
            report.probes["classified_error"] = live.get("classified_error")
            if live["classified_error"] == "authentication_required":
                report.authentication_valid = False
    elif report.headless_command_available and report.binary_available and not disabled:
        report.headless_probe_ok = False
        report.probes["headless_live"] = {
            "ok": False,
            "skipped": True,
            "reason": "live_probe_skipped",
        }
    else:
        report.headless_probe_ok = False

    reasons: list[str] = []
    if not report.binary_available:
        reasons.append("gemini_binary_missing")
    if report.binary_available and not report.help_ok:
        reasons.append("gemini_help_failed")
    if report.binary_available and not report.headless_command_available:
        reasons.append("gemini_headless_syntax_missing")
    if disabled:
        reasons.append("native_disabled_by_config")
    if report.authentication_valid is False:
        reasons.append("authentication_required" if report.probes.get("classified_error") == "authentication_required" else "authentication_missing")
    live = report.probes.get("headless_live") or {}
    if live.get("classified_error") and live.get("classified_error") not in {
        "authentication_required",  # already recorded above
    }:
        reasons.append(str(live["classified_error"]))
    elif (
        do_live
        and report.headless_command_available
        and not report.headless_probe_ok
        and not live.get("skipped")
        and not live.get("classified_error")
    ):
        reasons.append(f"headless_probe_failed:exit_{live.get('exit_code')}")
    elif not do_live and report.headless_command_available and not disabled:
        reasons.append("headless_probe_pending")

    report.environment_valid = (
        report.binary_available
        and report.help_ok
        and report.headless_command_available
        and not disabled
    )
    # Capability honesty: never native-ready / non_interactive without a real probe.
    report.native_execution_ready = (
        report.environment_valid
        and report.headless_probe_ok
        and report.authentication_valid is not False
    )
    report.fallback_only = not report.native_execution_ready
    report.reason = "; ".join(reasons) if reasons else None

    if report.native_execution_ready:
        report.recommended_action = "Gemini native execution looks ready."
    elif not report.binary_available:
        report.recommended_action = "Install Gemini CLI (`npm i -g @google/gemini-cli`) and ensure it is on PATH."
    elif not report.headless_command_available:
        report.recommended_action = "Upgrade Gemini CLI to a build that documents -p/--prompt non-interactive mode."
    elif report.authentication_valid is False:
        report.recommended_action = (
            "Authenticate or migrate Gemini CLI (gemini auth / Antigravity) using its existing flow."
        )
    elif live.get("classified_error") == "quota_exhausted":
        report.recommended_action = "Gemini quota exhausted; wait or switch account/project, then retry."
    elif disabled:
        report.recommended_action = "Native Gemini execution disabled by LOOP_GEMINI_NATIVE/settings."
    else:
        report.recommended_action = "Use prompt-file fallback until Gemini preflight passes."

    return report


__all__ = [
    "GeminiEnvReport",
    "auth_status",
    "build_headless_command",
    "classify_cli_error",
    "diagnose_gemini",
    "gemini_subprocess_env",
    "native_disabled_by_config",
    "parse_headless_syntax",
    "probe_gemini_binary",
    "probe_headless_invocation",
    "redact_secrets",
    "write_host_evidence",
]
