"""
Regression tests for verifier stdout/stderr redaction.

Previously, runners._run() returned raw combined stdout+stderr with no
redaction, and that raw text was written straight into evidence files
(pytest.txt, npm_test.txt, ruff.txt, etc.) with no pass through
security/redaction.py. A test failure message, a printed environment
dump, or a stack trace containing a real secret would be persisted
verbatim.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from uloop.cli import app
from uloop.control.engine import LoopEngine
from uloop.verify.runners import _run

SECRET = "sk-abc123def456ghi789"
PY = sys.executable


def _seed_project(root: Path, test_body: str) -> None:
    root.mkdir()
    for cmd in (
        ["git", "init"],
        ["git", "config", "user.email", "a@a.com"],
        ["git", "config", "user.name", "a"],
    ):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_leak.py").write_text(test_body, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _lenient_verify(engine: LoopEngine) -> None:
    engine.cfg.verify.lint_required = False
    engine.cfg.verify.unit_tests_required = True
    for key in (
        "run_secret_scan", "run_semgrep", "run_trivy", "run_a11y", "block_unavailable_required",
    ):
        setattr(engine.cfg.verify, key, False)


def test_run_redacts_secret_in_command_output(tmp_path: Path):
    """Unit-level: _run() itself must redact, not just its callers."""
    # Use sys.executable: "python3" is often absent on Windows PATH.
    code, out = _run(
        [PY, "-c", f'print("api_key={SECRET}")'], tmp_path
    )
    assert code == 0, out
    assert SECRET not in out
    assert "[REDACTED]" in out


def test_run_leaves_clean_output_unchanged(tmp_path: Path):
    code, out = _run([PY, "-c", 'print("all good, nothing sensitive here")'], tmp_path)
    assert code == 0, out
    assert "all good, nothing sensitive here" in out
    assert "[REDACTED]" not in out


def test_pytest_evidence_file_does_not_leak_secret_from_failure_message(tmp_path: Path):
    """End-to-end through the real engine: a failing test whose assertion
    message contains a secret-shaped string must not persist that secret
    into pytest.txt evidence."""
    root = tmp_path / "proj"
    _seed_project(root, f'def test_x():\n    assert False, "failed with api_key={SECRET}"\n')
    CliRunner().invoke(app, ["init", "--path", str(root)])

    engine = LoopEngine.from_root(root)
    _lenient_verify(engine)
    run = engine.start("Inspect repository", host="prompt_file", wait_for_host=False)
    engine.resume(run.run_id, host_done=True)

    evidence_dir = root / ".loop" / "evidence" / run.run_id
    pytest_txt = evidence_dir / "pytest.txt"
    assert pytest_txt.is_file()
    content = pytest_txt.read_text(encoding="utf-8")
    assert SECRET not in content
    assert "[REDACTED]" in content
    assert "AssertionError" in content  # redaction must not erase the actual failure signal


def test_verification_json_never_contains_the_secret(tmp_path: Path):
    """verification.json stores structured pass/fail/exit-code data, not
    raw output -- but this asserts the actual guarantee that matters: the
    secret must not appear there under any circumstance, structural or
    otherwise, and the defense-in-depth redact_json() wrap must not choke
    on the payload."""
    root = tmp_path / "proj"
    _seed_project(root, f'def test_x():\n    assert False, "failed with api_key={SECRET}"\n')
    CliRunner().invoke(app, ["init", "--path", str(root)])

    engine = LoopEngine.from_root(root)
    _lenient_verify(engine)
    run = engine.start("Inspect repository", host="prompt_file", wait_for_host=False)
    engine.resume(run.run_id, host_done=True)

    evidence_dir = root / ".loop" / "evidence" / run.run_id
    verification_json = evidence_dir / "verification.json"
    assert verification_json.is_file()
    content = verification_json.read_text(encoding="utf-8")
    assert SECRET not in content


def test_clean_run_is_unaffected_by_redaction(tmp_path: Path):
    """A run with no secrets anywhere must complete normally and its
    evidence must be readable, unredacted, ordinary text."""
    root = tmp_path / "proj"
    _seed_project(root, "def test_x():\n    assert True\n")
    CliRunner().invoke(app, ["init", "--path", str(root)])

    engine = LoopEngine.from_root(root)
    _lenient_verify(engine)
    run = engine.start("Inspect repository", host="prompt_file", wait_for_host=False)
    engine.resume(run.run_id, host_done=True)

    evidence_dir = root / ".loop" / "evidence" / run.run_id
    pytest_txt = evidence_dir / "pytest.txt"
    assert pytest_txt.is_file()
    content = pytest_txt.read_text(encoding="utf-8")
    assert "[REDACTED]" not in content
    assert "1 passed" in content
