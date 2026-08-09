"""Control-room bridge: reporting is best-effort, stop is authoritative.

These tests stand up a real HTTP server so the stdlib request path is exercised
end to end (headers, JSON bodies, query strings) rather than mocked away.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from uloop.control.bridge import Command, DashboardBridge


class _Recorder:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.polls: list[str] = []
        self.commands: list[dict[str, Any]] = []
        self.stop_flag = False
        self.status = 200
        self.body: str | None = None
        self.auth_seen: list[str | None] = []


@pytest.fixture
def dashboard():
    rec = _Recorder()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:  # keep test output clean
            pass

        def _respond(self, payload: dict[str, Any]) -> None:
            raw = (rec.body if rec.body is not None else json.dumps(payload)).encode()
            self.send_response(rec.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:  # stdlib handler naming
            rec.auth_seen.append(self.headers.get("authorization"))
            length = int(self.headers.get("content-length") or 0)
            rec.events.append(json.loads(self.rfile.read(length) or b"{}"))
            drained, rec.commands = rec.commands, []
            self._respond({"ok": True, "commands": drained})

        def do_GET(self) -> None:  # stdlib handler naming
            rec.auth_seen.append(self.headers.get("authorization"))
            rec.polls.append(self.path)
            drained, rec.commands = rec.commands, []
            self._respond({"ok": True, "commands": drained, "stop": rec.stop_flag})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    rec.url = f"http://{host}:{port}"  # type: ignore[attr-defined]
    try:
        yield rec
    finally:
        server.shutdown()
        server.server_close()


def test_no_dashboard_configured_means_no_bridge(monkeypatch):
    """The loop must be fully usable with no control room attached."""
    monkeypatch.delenv("ULOOP_DASHBOARD_URL", raising=False)
    monkeypatch.delenv("ULOOP_DASHBOARD", raising=False)
    assert DashboardBridge.from_env() is None


def test_env_var_configures_bridge(monkeypatch):
    monkeypatch.setenv("ULOOP_DASHBOARD_URL", "https://example.test/")
    monkeypatch.setenv("ULOOP_DASHBOARD_TOKEN", "tok")
    bridge = DashboardBridge.from_env()
    assert bridge is not None
    assert bridge.base_url == "https://example.test"  # trailing slash normalised
    assert bridge.token == "tok"


def test_emit_posts_event_and_returns_commands(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url, token="secret")
    dashboard.commands = [{"kind": "pause"}]
    commands = bridge.emit("run-1", "phase.start", phase="bounded_execution")

    assert dashboard.events[0]["run_id"] == "run-1"
    assert dashboard.events[0]["type"] == "phase.start"
    assert dashboard.events[0]["phase"] == "bounded_execution"
    assert [c.kind for c in commands] == ["pause"]
    assert dashboard.auth_seen[0] == "Bearer secret"


def test_emit_drops_none_fields_and_truncates_goal(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    bridge.emit("run-1", "run.start", goal="g" * 5000, detail=None)
    event = dashboard.events[0]
    assert "detail" not in event
    assert len(event["goal"]) == 500


def test_poll_honours_global_stop_flag(dashboard):
    """A latched dashboard stop is authoritative even with no queued command."""
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.stop_flag = True
    commands = bridge.poll("run-1")
    assert [c.kind for c in commands] == ["stop"]
    assert "run_id=run-1" in dashboard.polls[0]


def test_stop_is_not_duplicated_when_queued_and_latched(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.stop_flag = True
    dashboard.commands = [{"kind": "stop", "detail": "operator"}]
    commands = bridge.poll("run-1")
    assert [c.kind for c in commands] == ["stop"]
    assert commands[0].detail == "operator"


def test_unknown_commands_are_ignored(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.commands = [{"kind": "self_destruct"}, "resume", 42, {"nope": 1}]
    assert [c.kind for c in bridge.poll("run-1")] == ["resume"]


def test_garbage_response_body_never_raises(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.body = "<html>not json</html>"
    assert bridge.emit("run-1", "heartbeat") == []
    assert bridge.enabled is True  # a 200 with junk is not a transport failure


def test_bridge_disables_itself_after_repeated_failures():
    """Fail-open: an unreachable dashboard must not slow the loop forever."""
    bridge = DashboardBridge(base_url="http://127.0.0.1:9", timeout=0.5)
    for _ in range(3):
        assert bridge.emit("run-1", "heartbeat") == []
    assert bridge.enabled is False
    assert bridge.emit("run-1", "heartbeat") == []  # still silent, still no raise


def test_http_error_status_counts_as_failure(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.status = 500
    assert bridge.emit("run-1", "heartbeat") == []
    assert bridge.failures == 1


def test_ping_reports_reachability(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    ok, detail = bridge.ping()
    assert ok is True
    assert detail

    unreachable = DashboardBridge(base_url="http://127.0.0.1:9", timeout=0.5)
    ok, detail = unreachable.ping()
    assert ok is False


def test_ping_explains_unauthorized(dashboard):
    bridge = DashboardBridge(base_url=dashboard.url)
    dashboard.status = 401
    ok, detail = bridge.ping()
    assert ok is False
    assert "unauthorized" in detail.lower()


def test_command_parse_normalises_case_and_shape():
    assert Command.parse(" STOP ") == Command(kind="stop")
    assert Command.parse({"type": "Pause", "reason": "coffee"}) == Command(
        kind="pause", detail="coffee"
    )
    assert Command.parse(None) is None
