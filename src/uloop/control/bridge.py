"""Native control-room bridge: report loop state, honour operator commands.

Design constraints (deliberate):

* **Fail-open, never fail-loud.** The bridge is observability plus a
  cooperative stop channel. A dashboard that is down, slow, or returning
  garbage must never change the outcome of a run, so every network path is
  wrapped and errors are counted, not raised. After
  ``MAX_CONSECUTIVE_FAILURES`` the bridge disables itself for the rest of the
  run and says so once in the log.
* **Stdlib only.** ``urllib.request`` keeps ``requests`` out of the runtime
  dependency set; the CLI must install cleanly on a bare interpreter.
* **Redacted payloads.** Only run identifiers, phase names, statuses, gate
  names and numeric budgets leave the machine. No diffs, no file contents, no
  prompts, no environment. Goal text is truncated because it is operator-typed
  and shows up in the UI.
* **Stop is cooperative and honest.** The bridge cannot kill a host mid
  syscall; it delivers stop at the next phase boundary. The dashboard says the
  same thing, and so do the docs.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from uloop.logging_setup import get_logger

log = get_logger("bridge")

MAX_CONSECUTIVE_FAILURES = 3
GOAL_MAX = 500
MESSAGE_MAX = 4000
DEFAULT_TIMEOUT = 5.0

#: Operator directives the engine knows how to honour.
KNOWN_COMMANDS = ("stop", "pause", "resume")


@dataclass
class Command:
    """One operator directive drained from the control room."""

    kind: str
    detail: str | None = None

    @classmethod
    def parse(cls, raw: Any) -> Command | None:
        if isinstance(raw, str):
            kind = raw
            detail = None
        elif isinstance(raw, dict):
            kind = str(raw.get("kind") or raw.get("type") or "")
            detail = raw.get("detail") or raw.get("reason")
            detail = str(detail) if detail is not None else None
        else:
            return None
        kind = kind.strip().lower()
        if kind not in KNOWN_COMMANDS:
            return None
        return cls(kind=kind, detail=detail)


@dataclass
class DashboardBridge:
    """Reports run progress to a control room and drains operator commands.

    ``base_url`` points at the dashboard root (not the API path); the bridge
    appends ``/api/public/loop/events`` and ``/api/public/loop/poll`` itself so
    operators can paste the URL straight from the browser.
    """

    base_url: str
    token: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    enabled: bool = True
    failures: int = 0
    sent: int = 0
    _reported_down: bool = field(default=False, repr=False)

    # ---------------------------------------------------------------- factory

    @classmethod
    def from_env(
        cls,
        url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
    ) -> DashboardBridge | None:
        """Build a bridge from explicit args falling back to the environment.

        Returns ``None`` when no dashboard is configured — the default. The
        loop must be fully usable with no control room attached.
        """
        resolved_url = (
            url
            or os.environ.get("ULOOP_DASHBOARD_URL")
            or os.environ.get("ULOOP_DASHBOARD")
            or ""
        ).strip()
        if not resolved_url:
            return None
        resolved_token = (token or os.environ.get("ULOOP_DASHBOARD_TOKEN") or "").strip() or None
        resolved_timeout = timeout
        if resolved_timeout is None:
            raw = os.environ.get("ULOOP_DASHBOARD_TIMEOUT")
            try:
                resolved_timeout = float(raw) if raw else DEFAULT_TIMEOUT
            except ValueError:
                resolved_timeout = DEFAULT_TIMEOUT
        return cls(
            base_url=resolved_url.rstrip("/"),
            token=resolved_token,
            timeout=max(0.5, min(60.0, resolved_timeout)),
        )

    # ------------------------------------------------------------- internals

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        return headers

    def _url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}{path}"

    def _fail(self, what: str, exc: Exception) -> None:
        self.failures += 1
        if not self._reported_down:
            self._reported_down = True
            log.warning("dashboard_unreachable", what=what, error=str(exc)[:200])
        if self.failures >= MAX_CONSECUTIVE_FAILURES and self.enabled:
            self.enabled = False
            log.warning(
                "dashboard_disabled",
                reason=f"{self.failures} consecutive failures; loop continues without reporting",
            )

    def _request(self, url: str, payload: dict[str, Any] | None, method: str) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=body, headers=self._headers(), method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read(1_000_000).decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    # ----------------------------------------------------------------- public

    def emit(self, run_id: str, type: str, **fields: Any) -> list[Command]:
        """Post one event; returns operator commands the dashboard handed back.

        Never raises. On failure the return value is an empty command list, so
        callers treat an unreachable dashboard exactly like a quiet one.
        """
        if not self.enabled or not run_id:
            return []
        payload: dict[str, Any] = {"run_id": run_id, "type": type}
        for key, value in fields.items():
            if value is None:
                continue
            if key == "goal" and isinstance(value, str):
                value = value[:GOAL_MAX]
            elif key == "message" and isinstance(value, str):
                value = value[:MESSAGE_MAX]
            payload[key] = value
        try:
            data = self._request(self._url("/api/public/loop/events"), payload, "POST")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            self._fail(f"emit:{type}", exc)
            return []
        self.failures = 0
        self.sent += 1
        raw_commands = data.get("commands") or []
        if not isinstance(raw_commands, list):
            return []
        return [c for c in (Command.parse(item) for item in raw_commands) if c]

    def poll(self, run_id: str) -> list[Command]:
        """Drain pending operator commands without reporting an event."""
        if not self.enabled or not run_id:
            return []
        query = urllib.parse.urlencode({"run_id": run_id})
        try:
            data = self._request(self._url(f"/api/public/loop/poll?{query}"), None, "GET")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            self._fail("poll", exc)
            return []
        self.failures = 0
        raw_commands = data.get("commands") or []
        commands = (
            [c for c in (Command.parse(item) for item in raw_commands) if c]
            if isinstance(raw_commands, list)
            else []
        )
        # A dashboard may latch a global emergency stop without queueing a
        # per-run command; honour the flag too so the latch is authoritative.
        if data.get("stop") and not any(c.kind == "stop" for c in commands):
            commands.append(Command(kind="stop", detail="dashboard stop flag"))
        return commands

    def ping(self) -> tuple[bool, str]:
        """Check reachability without registering a run. Used by the CLI."""
        try:
            self._request(self._url("/api/public/loop/poll?run_id=uloop-ping"), None, "GET")
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                # Endpoint answered; it just rejected the synthetic run id.
                return True, f"reachable (HTTP {exc.code} for probe run id)"
            if exc.code == 401:
                return False, "unauthorized — set ULOOP_DASHBOARD_TOKEN to the dashboard's ingest token"
            return False, f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return False, str(exc)[:200]
        return True, "reachable"
