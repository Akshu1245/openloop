"""Tests for readiness scoring, focused on the previously-missing
parallel_engine/multi_agent categories and the previously-hardcoded
resume category."""

from __future__ import annotations

import subprocess
from pathlib import Path

from typer.testing import CliRunner

from uloop.cli import app
from uloop.readiness.score import (
    _score_multi_agent,
    _score_parallel_engine,
    _score_resume,
    compute_readiness,
)


def _init_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    CliRunner().invoke(app, ["init", "--path", str(root)])
    return root


def test_parallel_engine_category_present(tmp_path: Path):
    report = compute_readiness(_init_project(tmp_path))
    assert "parallel_engine" in report.categories
    # This repo genuinely has the dispatcher with the production
    # signature -- full credit, not a placeholder value.
    assert report.categories["parallel_engine"] == 5


def test_multi_agent_category_present(tmp_path: Path):
    report = compute_readiness(_init_project(tmp_path))
    assert "multi_agent" in report.categories
    assert report.categories["multi_agent"] == 5


def test_resume_category_is_not_hardcoded(tmp_path: Path):
    """The old implementation was `cats["resume"] = 5` with no check at
    all. Prove the new one actually varies by feeding it real vs.
    missing/unhardened store files."""
    hardened_dir = tmp_path / "hardened_pkg" / "src" / "uloop"
    (hardened_dir / "orchestration").mkdir(parents=True)
    (hardened_dir / "memory").mkdir(parents=True)
    (hardened_dir / "orchestration" / "store.py").write_text(
        "from uloop.sqlite_utils import harden_sqlite_engine\nharden_sqlite_engine(engine)\n",
        encoding="utf-8",
    )
    (hardened_dir / "memory" / "store.py").write_text(
        "from uloop.sqlite_utils import harden_sqlite_engine\nharden_sqlite_engine(engine)\n",
        encoding="utf-8",
    )
    assert _score_resume(tmp_path / "hardened_pkg") == 5

    partial_dir = tmp_path / "partial_pkg" / "src" / "uloop"
    (partial_dir / "orchestration").mkdir(parents=True)
    (partial_dir / "memory").mkdir(parents=True)
    (partial_dir / "orchestration" / "store.py").write_text(
        "from uloop.sqlite_utils import harden_sqlite_engine\n", encoding="utf-8"
    )
    (partial_dir / "memory" / "store.py").write_text("# no hardening here\n", encoding="utf-8")
    assert _score_resume(tmp_path / "partial_pkg") == 2

    unhardened_dir = tmp_path / "unhardened_pkg" / "src" / "uloop"
    (unhardened_dir / "orchestration").mkdir(parents=True)
    (unhardened_dir / "memory").mkdir(parents=True)
    (unhardened_dir / "orchestration" / "store.py").write_text("# plain\n", encoding="utf-8")
    (unhardened_dir / "memory" / "store.py").write_text("# plain\n", encoding="utf-8")
    assert _score_resume(tmp_path / "unhardened_pkg") == 0

    missing_dir = tmp_path / "missing_pkg"
    assert _score_resume(missing_dir) == 0


def test_resume_score_reflects_this_repos_real_state(tmp_path: Path):
    """This repository itself must score full marks -- the hardening from
    the prior pass is genuinely wired in, not just claimed."""
    report = compute_readiness(_init_project(tmp_path))
    assert report.categories["resume"] == 5


def test_multi_agent_score_scales_with_role_file_count(tmp_path: Path):
    empty_pkg = tmp_path / "empty_pkg" / "src" / "uloop" / "agent_defs"
    empty_pkg.mkdir(parents=True)
    assert _score_multi_agent(tmp_path / "empty_pkg") == 0

    one_role_pkg = tmp_path / "one_role_pkg" / "src" / "uloop" / "agent_defs"
    one_role_pkg.mkdir(parents=True)
    (one_role_pkg / "solo_agent.md").write_text("---\nname: solo\n---\n", encoding="utf-8")
    assert _score_multi_agent(tmp_path / "one_role_pkg") == 2

    three_role_pkg = tmp_path / "three_role_pkg" / "src" / "uloop" / "agent_defs"
    three_role_pkg.mkdir(parents=True)
    for name in ("a", "b", "c"):
        (three_role_pkg / f"{name}_agent.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    assert _score_multi_agent(tmp_path / "three_role_pkg") == 5

    no_dir_pkg = tmp_path / "no_dir_pkg"
    assert _score_multi_agent(no_dir_pkg) == 0


def test_parallel_engine_score_zero_when_module_missing(tmp_path: Path, monkeypatch):
    """If the dispatcher module genuinely can't be found, this must score
    0, not silently pass."""
    import importlib.util

    original_find_spec = importlib.util.find_spec

    def _fake_find_spec(name, *args, **kwargs):
        if name == "uloop.orchestration.dispatcher":
            return None
        return original_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    assert _score_parallel_engine() == 0


def test_readiness_total_stays_within_bounds(tmp_path: Path):
    """Adding two new 5-point categories must not push the total over
    100 (compute_readiness already clamps, but assert the invariant
    explicitly since the raw category sum now exceeds 100 by design)."""
    report = compute_readiness(_init_project(tmp_path))
    assert 0 <= report.score <= 100
