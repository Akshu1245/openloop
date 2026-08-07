"""Codex environment audit, model-cache repair, and preflight diagnostics."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from uloop.hosts.codex_skills import (
    SkillScanSummary,
    default_agents_skills_dir,
    default_codex_skills_dirs,
    scan_skills_dir,
)
from uloop.hosts.util import run_cmd, which

VALID_REASONING_EFFORTS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh"}
)
REASONING_KEY_HINTS = frozenset(
    {
        "effort",
        "reasoning_effort",
        "default_reasoning_effort",
        "default_reasoning_level",
        "reasoning_level",
        "model_reasoning_effort",
    }
)


@dataclass
class PathChange:
    path: str
    action: str  # backed_up | patched | renamed | skipped
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CodexEnvReport:
    binary: str | None = None
    version: str | None = None
    binary_available: bool = False
    help_ok: bool = False
    headless_command_available: bool = False
    skills_ok: bool = False
    model_metadata_ok: bool = False
    authentication_valid: bool | None = None
    environment_valid: bool = False
    native_execution_ready: bool = False
    fallback_only: bool = True
    reason: str | None = None
    recommended_action: str | None = None
    skill_summary: dict[str, Any] = field(default_factory=dict)
    model_cache: dict[str, Any] = field(default_factory=dict)
    config_paths: list[str] = field(default_factory=list)
    changes: list[PathChange] = field(default_factory=list)
    probes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        # asdict() already recursively converts nested dataclasses (PathChange
        # included), so `changes` is already a list of plain dicts here.
        return asdict(self)

    def preflight_fields(self) -> dict[str, Any]:
        return {
            "binary_available": self.binary_available,
            "headless_command_available": self.headless_command_available,
            "environment_valid": self.environment_valid,
            "authentication_valid": self.authentication_valid,
            "native_execution_ready": self.native_execution_ready,
            "reason": self.reason,
        }


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S")


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def models_cache_path() -> Path:
    return codex_home() / "models_cache.json"


def config_toml_path() -> Path:
    return codex_home() / "config.toml"


def auth_path() -> Path:
    return codex_home() / "auth.json"


def read_config_model() -> str | None:
    """Return configured model name from config.toml (no secrets)."""
    cfg = config_toml_path()
    if not cfg.is_file():
        return None
    for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("#") or "=" not in s:
            continue
        key, _, val = s.partition("=")
        if key.strip() == "model":
            return val.strip().strip("\"'")
    return None


def backup_beside(path: Path, ts: str | None = None) -> Path:
    stamp = ts or _timestamp()
    dest = path.with_name(f"{path.name}.bak-{stamp}")
    dest.write_bytes(path.read_bytes())
    return dest


def _is_reasoning_effort_field(key: str, path: str) -> bool:
    key_l = key.lower()
    if key_l in REASONING_KEY_HINTS:
        return True
    return bool(
        key_l == "effort"
        and ("reasoning" in path.lower() or "supported_reasoning" in path.lower())
    )


def _walk_fix_reasoning_max(obj: Any, path: str = "$") -> list[tuple[str, Any, Any]]:
    """Find reasoning-effort fields with values Codex 0.98 rejects (e.g. max, ultra)."""
    hits: list[tuple[str, Any, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}"
            if (
                isinstance(v, str)
                and _is_reasoning_effort_field(str(k), path)
                and v not in VALID_REASONING_EFFORTS
            ):
                hits.append((p, k, v))
            hits.extend(_walk_fix_reasoning_max(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_walk_fix_reasoning_max(v, f"{path}[{i}]"))
    return hits


def _apply_max_to_xhigh(obj: Any, path: str = "$") -> int:
    """Map unsupported reasoning effort values (max/ultra/...) to xhigh."""
    changed = 0
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            p = f"{path}.{k}"
            if (
                isinstance(v, str)
                and _is_reasoning_effort_field(str(k), path)
                and v not in VALID_REASONING_EFFORTS
            ):
                obj[k] = "xhigh"
                changed += 1
                continue
            changed += _apply_max_to_xhigh(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            changed += _apply_max_to_xhigh(v, f"{path}[{i}]")
    return changed


def inspect_models_cache(path: Path | None = None) -> dict[str, Any]:
    cache = path or models_cache_path()
    info: dict[str, Any] = {
        "path": str(cache),
        "exists": cache.is_file(),
        "ok": False,
        "invalid_max_paths": [],
        "error": None,
    }
    if not cache.is_file():
        info["ok"] = True
        info["error"] = "cache_missing_will_rebuild"
        return info
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"json_error:{type(exc).__name__}"
        return info
    hits = _walk_fix_reasoning_max(data)
    info["invalid_max_paths"] = [h[0] for h in hits]
    info["ok"] = len(hits) == 0
    if hits:
        info["error"] = f"invalid_reasoning_effort_max:{len(hits)}"
    return info


def _surgical_fix_reasoning_efforts(text: str) -> tuple[str, int]:
    """
    Replace unsupported reasoning effort tokens in-place without JSON round-trip
    (preserves unknown fields Codex still expects).
    """
    count = 0
    keys = sorted(REASONING_KEY_HINTS | {"effort"}, key=len, reverse=True)

    def repl(match: re.Match[str]) -> str:
        nonlocal count
        val = match.group(2)
        if val in VALID_REASONING_EFFORTS:
            return match.group(0)
        count += 1
        return f'{match.group(1)}"xhigh"'

    out = text
    for key in keys:
        out = re.sub(
            rf'("{re.escape(key)}"\s*:\s*)"(max|ultra|extreme|highest)"',
            repl,
            out,
            flags=re.IGNORECASE,
        )
    return out, count


def repair_models_cache(
    *,
    prefer_rename: bool = True,
    path: Path | None = None,
) -> list[PathChange]:
    """
    Backup then fix models cache.

    Strategy:
    1. Timestamped backup beside the file
    2. Surgically convert unsupported reasoning efforts (max/ultra/...) → xhigh
       without JSON round-trip, so schema fields stay intact
    3. Keep a `*.invalid-<ts>` snapshot of the pre-patch bytes
    """
    cache = path or models_cache_path()
    changes: list[PathChange] = []
    if not cache.is_file():
        changes.append(PathChange(str(cache), "skipped", "missing"))
        return changes

    stamp = _timestamp()
    bak = backup_beside(cache, stamp)
    changes.append(PathChange(str(bak), "backed_up", f"source={cache}"))

    info = inspect_models_cache(cache)
    if info.get("ok"):
        changes.append(PathChange(str(cache), "skipped", "already_valid"))
        return changes

    raw = cache.read_text(encoding="utf-8")
    if prefer_rename:
        invalid_copy = cache.with_name(f"{cache.name}.invalid-{stamp}")
        if not invalid_copy.exists():
            invalid_copy.write_bytes(bak.read_bytes())
            changes.append(
                PathChange(str(invalid_copy), "renamed", "pre_patch_snapshot")
            )
    patched, n = _surgical_fix_reasoning_efforts(raw)
    # Fallback to structured walk if regex found nothing but inspect disagrees
    if n == 0:
        data = json.loads(raw)
        n = _apply_max_to_xhigh(data)
        patched = json.dumps(data, indent=2)
    cache.write_text(patched, encoding="utf-8")
    changes.append(PathChange(str(cache), "patched", f"unsupported_effort_to_xhigh={n}"))
    return changes


def repair_config_reasoning_effort(path: Path | None = None) -> list[PathChange]:
    """If config.toml sets model_reasoning_effort = \"max\", change to xhigh."""
    cfg = path or config_toml_path()
    changes: list[PathChange] = []
    if not cfg.is_file():
        return [PathChange(str(cfg), "skipped", "missing")]
    text = cfg.read_text(encoding="utf-8")
    pattern = re.compile(
        r'^(\s*model_reasoning_effort\s*=\s*)["\']max["\']\s*$',
        re.MULTILINE,
    )
    if not pattern.search(text):
        return [PathChange(str(cfg), "skipped", "no_max_reasoning_effort")]
    stamp = _timestamp()
    bak = backup_beside(cfg, stamp)
    changes.append(PathChange(str(bak), "backed_up", f"source={cfg}"))
    new_text = pattern.sub(r'\1"xhigh"', text)
    cfg.write_text(new_text, encoding="utf-8")
    changes.append(PathChange(str(cfg), "patched", "model_reasoning_effort max->xhigh"))
    return changes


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
    "session expired",
    "api key not found",
    "missing api key",
    "401",
    "403",
)
QUOTA_HINTS = (
    "quota",
    "rate limit",
    "rate-limit",
    "resource exhausted",
    "too many requests",
    "usage limit",
    "usage cap",
    "exceeded your",
    "billing",
    "insufficient credits",
    "insufficient_quota",
    "429",
)
UNSUPPORTED_MODEL_HINTS = (
    "unsupported model",
    "unknown model",
    "model not found",
    "invalid model",
    "does not support model",
)
CLI_VERSION_HINTS = (
    "unknown option",
    "unexpected argument",
    "invalid option",
    "unrecognized argument",
    "unsupported flag",
)
RETRY_AFTER_RE = re.compile(
    r"retry[\s_-]?after[:\s]+([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+-]+|[0-9]+\s*(?:s|sec|seconds|m|min|minutes|h|hours))",
    re.IGNORECASE,
)


def classify_cli_error(text: str) -> str | None:
    """
    Classify a raw CLI stdout/stderr blob into a stable failure category.

    [Guessing] hint phrasing: not verified against a live Codex CLI failure
    (this sandbox has no Codex credentials/quota to trigger one), so hints
    are based on common OpenAI-CLI-style error language. Treat this as a
    best-effort classifier layered on top of the honest raw exit code /
    exit reason, not a replacement for it — raw_exit_reason is always
    preserved alongside classified_reason so nothing is silently lost if a
    real message doesn't match these hints yet.
    """
    lower = (text or "").lower()
    if any(h in lower for h in AUTH_FAIL_HINTS):
        return "authentication_required"
    if any(h in lower for h in QUOTA_HINTS):
        return "quota_exhausted"
    if any(h in lower for h in UNSUPPORTED_MODEL_HINTS):
        return "unsupported_model"
    if any(h in lower for h in CLI_VERSION_HINTS):
        return "unsupported_cli_version"
    return None


def parse_retry_after(text: str) -> str | None:
    """Best-effort extraction of a retry-after hint from CLI output. [Guessing] format."""
    match = RETRY_AFTER_RE.search(text or "")
    if not match:
        return None
    return match.group(1)


def auth_status() -> bool | None:
    """
    Return True if auth material appears present, False if clearly missing,
    None if indeterminate (do not print secrets).
    """
    p = auth_path()
    if not p.is_file():
        # OPENAI_API_KEY may still work
        return bool(os.environ.get("OPENAI_API_KEY"))
    try:
        raw = p.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    # Presence-only checks — never return secret values
    tokens = []
    for key in ("access_token", "refresh_token", "token", "api_key", "OPENAI_API_KEY"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            tokens.append(key)
    tokens_obj = data.get("tokens")
    if isinstance(tokens_obj, dict) and any(
        isinstance(v, str) and v.strip() for v in tokens_obj.values()
    ):
        tokens.append("tokens")
    return bool(tokens) or bool(os.environ.get("OPENAI_API_KEY"))


SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|bearer)\s*[:=]\s*\S+"),
    re.compile(r"sk-[A-Za-z0-9_-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
]


def redact_secrets(text: str) -> str:
    out = text
    for pat in SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            key_l = str(k).lower()
            if any(
                s in key_l
                for s in ("token", "secret", "password", "api_key", "authorization")
            ) and isinstance(v, str):
                out[k] = "[REDACTED]"
            else:
                out[k] = _redact_obj(v)
        return out
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    return obj


async def probe_codex_binary() -> dict[str, Any]:
    binary = which("codex")
    result: dict[str, Any] = {
        "binary": binary,
        "binary_available": bool(binary),
        "version": None,
        "help_ok": False,
        "help_excerpt": "",
        "headless_command_available": False,
        "version_exit": None,
        "help_exit": None,
    }
    if not binary:
        return result
    vcode, vout, verr = await run_cmd([binary, "--version"], timeout=20)
    result["version_exit"] = vcode
    version_text = (vout or verr).strip().splitlines()[0] if (vout or verr).strip() else None
    result["version"] = version_text
    hcode, hout, herr = await run_cmd([binary, "--help"], timeout=20)
    result["help_exit"] = hcode
    help_text = hout + "\n" + herr
    result["help_ok"] = hcode == 0
    result["help_excerpt"] = redact_secrets(help_text[:500])
    lower = help_text.lower()
    result["headless_command_available"] = hcode == 0 and (
        "exec" in lower or "non-interactive" in lower or "headless" in lower
    )
    return result


_CORRUPT_CLOSE_LINE = re.compile(r"^---\s+\S")


def quick_skill_issues(skills_dir: Path, *, limit: int = 50) -> list[dict[str, str]]:
    """
    Fast skill health probe (first ~40 lines / file, regex only).
    Used during host detect; full YAML validation runs in doctor/inspect.
    """
    issues: list[dict[str, str]] = []
    if not skills_dir.is_dir():
        return issues
    for child in skills_dir.iterdir():
        if len(issues) >= limit:
            break
        if not child.is_dir() or child.name.startswith(".") or ".disabled" in child.name:
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            with skill_md.open(encoding="utf-8", errors="replace") as fh:
                head_lines = []
                for _ in range(40):
                    line = fh.readline()
                    if not line:
                        break
                    head_lines.append(line.rstrip("\n"))
        except OSError:
            continue
        if not head_lines or not head_lines[0].startswith("---"):
            continue
        for idx, line in enumerate(head_lines[1:], start=1):
            if _CORRUPT_CLOSE_LINE.match(line):
                issues.append({"skill": child.name, "reason": f"corrupt_close:{line.strip()}"})
                break
            if line.strip() == "---":
                rest = head_lines[idx + 1 :]
                j = 0
                while j < len(rest) and not rest[j].strip():
                    j += 1
                # A second --- is only duplicate YAML FM when followed by YAML keys.
                # Bare --- before a Markdown heading is a horizontal rule — ignore.
                if j < len(rest) and rest[j].strip() == "---":
                    after = rest[j + 1 :]
                    k = 0
                    while k < len(after) and not after[k].strip():
                        k += 1
                    if k < len(after) and re.match(
                        r"^[A-Za-z_][\w-]*\s*:", after[k].strip()
                    ):
                        issues.append(
                            {"skill": child.name, "reason": "duplicate_front_matter"}
                        )
                break
    return issues


def scan_all_skill_dirs(*, repair: bool = False) -> list[SkillScanSummary]:
    summaries: list[SkillScanSummary] = []
    seen: set[str] = set()
    for d in default_codex_skills_dirs():
        key = str(d.resolve()) if d.exists() else str(d)
        if key in seen:
            continue
        seen.add(key)
        if d == default_agents_skills_dir() or d.exists():
            summaries.append(scan_skills_dir(d, repair=repair, allow_disable=True))
    return summaries


async def diagnose_codex(*, repair: bool = False, deep: bool = True) -> CodexEnvReport:
    report = CodexEnvReport()
    report.config_paths = [
        str(codex_home()),
        str(config_toml_path()),
        str(models_cache_path()),
        str(default_agents_skills_dir()),
    ]
    # APPDATA / LOCALAPPDATA probe (paths only)
    for base_name, base in (
        ("APPDATA", os.environ.get("APPDATA")),
        ("LOCALAPPDATA", os.environ.get("LOCALAPPDATA")),
    ):
        if not base:
            continue
        for name in ("Codex", "codex", "openai-codex"):
            p = Path(base) / name
            if p.exists():
                report.config_paths.append(str(p))

    probe = await probe_codex_binary()
    report.probes["binary"] = probe
    report.binary = probe.get("binary")
    report.version = probe.get("version")
    report.binary_available = bool(probe.get("binary_available"))
    report.help_ok = bool(probe.get("help_ok"))
    report.headless_command_available = bool(probe.get("headless_command_available"))

    skill_summaries: list[SkillScanSummary] = []
    if deep or repair:
        skill_summaries = scan_all_skill_dirs(repair=repair)
        report.skill_summary = {
            "dirs": [s.to_dict() for s in skill_summaries],
            "invalid": sum(s.still_invalid for s in skill_summaries),
            "repaired": sum(s.repaired for s in skill_summaries),
            "disabled": sum(s.disabled for s in skill_summaries),
            "valid": sum(s.valid for s in skill_summaries),
            "mode": "deep",
        }
        report.skills_ok = report.skill_summary["invalid"] == 0
    else:
        quick = []
        for d in default_codex_skills_dirs():
            if d.exists() or d == default_agents_skills_dir():
                quick.extend(quick_skill_issues(d))
        report.skill_summary = {
            "dirs": [],
            "invalid": len(quick),
            "repaired": 0,
            "disabled": 0,
            "valid": None,
            "mode": "quick",
            "issues": quick[:40],
        }
        report.skills_ok = len(quick) == 0

    cache_info = inspect_models_cache()
    report.model_cache = cache_info
    if repair and not cache_info.get("ok"):
        report.changes.extend(repair_models_cache(prefer_rename=True))
        cache_info = inspect_models_cache()
        report.model_cache = cache_info
        report.changes.extend(repair_config_reasoning_effort())
        report.model_metadata_ok = bool(cache_info.get("ok")) or cache_info.get(
            "error"
        ) == "cache_missing_will_rebuild"
    else:
        report.model_metadata_ok = bool(cache_info.get("ok")) or cache_info.get(
            "error"
        ) == "cache_missing_will_rebuild"

    if repair:
        for s in skill_summaries:
            for r in s.reports:
                if r.status in {"repaired", "disabled"} and r.backup_path:
                    report.changes.append(
                        PathChange(r.backup_path, "backed_up", r.status)
                    )

    report.authentication_valid = auth_status()
    configured_model = read_config_model()
    report.probes["configured_model"] = configured_model
    # Known client/model skew: gpt-5.6-terra requires newer Codex than 0.98.0
    model_skew = bool(
        configured_model
        and ("terra" in configured_model.lower() or "gpt-5.6" in configured_model.lower())
        and report.version
        and "0.98" in str(report.version)
    )
    if model_skew:
        report.probes["model_client_skew"] = True

    reasons: list[str] = []
    if not report.binary_available:
        reasons.append("codex_binary_missing")
    if report.binary_available and not report.help_ok:
        reasons.append("codex_help_failed")
    if report.binary_available and not report.headless_command_available:
        reasons.append("codex_exec_not_detected")
    if not report.skills_ok:
        reasons.append(
            f"invalid_skills:{report.skill_summary.get('invalid', 0)}"
        )
    if not report.model_metadata_ok:
        reasons.append(cache_info.get("error") or "model_metadata_invalid")
    if report.authentication_valid is False:
        reasons.append("authentication_missing")
    if model_skew:
        reasons.append(
            f"model_client_skew:{configured_model}_needs_newer_than_{report.version}"
        )

    report.environment_valid = (
        report.binary_available
        and report.help_ok
        and report.skills_ok
        and report.model_metadata_ok
        and not model_skew
    )
    report.native_execution_ready = (
        report.environment_valid
        and report.headless_command_available
        and report.authentication_valid is not False
    )
    report.fallback_only = not report.native_execution_ready
    report.reason = "; ".join(reasons) if reasons else None

    if report.native_execution_ready:
        report.recommended_action = "Codex native execution looks ready."
    elif not report.binary_available:
        report.recommended_action = "Install Codex CLI and ensure it is on PATH."
    elif model_skew:
        report.recommended_action = (
            "Upgrade Codex CLI, or set a model supported by 0.98.0 "
            '(e.g. model = "gpt-5.4" in ~/.codex/config.toml).'
        )
    elif not report.skills_ok or not report.model_metadata_ok:
        report.recommended_action = "Run: loop doctor --host codex --repair"
    elif report.authentication_valid is False:
        report.recommended_action = "Authenticate Codex (codex login) or set a valid auth session."
    else:
        report.recommended_action = "Use prompt-file fallback until Codex preflight passes."

    return report


def write_host_evidence(run_dir: Path, payload: dict[str, Any]) -> Path:
    """Persist redacted host evidence under .loop/evidence/<run-id>/host/."""
    host_dir = run_dir / "host"
    host_dir.mkdir(parents=True, exist_ok=True)
    safe = _redact_obj(payload)
    path = host_dir / "preflight.json"
    path.write_text(json.dumps(safe, indent=2, default=str), encoding="utf-8")
    return path
