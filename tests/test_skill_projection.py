from __future__ import annotations

from pathlib import Path

from uloop.hosts.skill_projection import (
    MAX_PROJECTED_SKILLS,
    build_isolated_host_home,
    cleanup_host_home,
)
from uloop.skills.loader import Skill, select_skills


def test_skill_selection_prefers_metadata_match(tmp_path: Path) -> None:
    deploy = Skill(
        name="deployment",
        path=tmp_path / "deploy.md",
        body="# deploy",
        tools=[],
        description="Ship a web service safely",
        tags=["deploy", "production"],
        triggers=["release", "deployment"],
    )
    coding = Skill(name="coding", path=tmp_path / "coding.md", body="# coding", tools=[])
    selected = select_skills([coding, deploy], "deploy this service for production", limit=1)
    assert selected == [deploy]


def _skill(name: str) -> Skill:
    return Skill(name=name, path=Path(f"/fake/{name}/SKILL.md"), body=f"# {name}\nbody", tools=[])


def test_only_selected_skills_are_projected(tmp_path: Path):
    """
    Regression scenario for the reported problem: a global skill directory
    with ~1260 skills should not leak into the child host's isolated home —
    only the task-selected subset should appear there.
    """
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    # Simulate a large global skill set that must NOT end up in the
    # projected home (there is nothing here for build_isolated_host_home to
    # even see, since it only writes what it's given in selected_skills —
    # this asserts that contract).
    selected = [_skill(f"relevant-skill-{i}") for i in range(3)]

    projection = build_isolated_host_home(
        host_id="codex",
        run_id="run_skill_test",
        loop_root=tmp_path,
        selected_skills=selected,
        real_home=real_home,
    )
    assert projection is not None
    skills_dir = projection.path / "skills"
    written = sorted(p.name for p in skills_dir.iterdir())
    assert written == [f"relevant-skill-{i}" for i in range(3)]
    assert len(written) < 20


def test_projection_caps_at_max_projected_skills(tmp_path: Path):
    selected = [_skill(f"skill-{i}") for i in range(50)]
    projection = build_isolated_host_home(
        host_id="codex",
        run_id="run_cap_test",
        loop_root=tmp_path,
        selected_skills=selected,
        real_home=tmp_path / "real_home",
    )
    assert projection is not None
    assert len(projection.skills_written) == MAX_PROJECTED_SKILLS
    assert len(projection.skills_written) < 20


def test_projection_preserves_allowlisted_auth_files(tmp_path: Path):
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    (real_home / "auth.json").write_text('{"token": "fake"}', encoding="utf-8")
    (real_home / "config.toml").write_text('model = "gpt-x"', encoding="utf-8")
    # A large, irrelevant skills directory that must NOT be copied.
    (real_home / "skills").mkdir()
    for i in range(30):
        (real_home / "skills" / f"unrelated-{i}.md").write_text("noise", encoding="utf-8")

    projection = build_isolated_host_home(
        host_id="codex",
        run_id="run_auth_test",
        loop_root=tmp_path,
        selected_skills=[_skill("only-this-one")],
        real_home=real_home,
    )
    assert projection is not None
    assert (projection.path / "auth.json").read_text(encoding="utf-8") == '{"token": "fake"}'
    assert (projection.path / "config.toml").is_file()
    assert projection.env == {"CODEX_HOME": str(projection.path)}

    # The isolated skills dir must contain ONLY the selected skill, never
    # the 30 unrelated files that lived in the real home's skills dir.
    skills_dir = projection.path / "skills"
    names = sorted(p.name for p in skills_dir.iterdir())
    assert names == ["only-this-one"]


def test_projection_does_not_copy_unlisted_files(tmp_path: Path):
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    (real_home / "auth.json").write_text("{}", encoding="utf-8")
    (real_home / "some_other_secret_file.txt").write_text("do-not-copy-me", encoding="utf-8")

    projection = build_isolated_host_home(
        host_id="codex",
        run_id="run_allowlist_test",
        loop_root=tmp_path,
        selected_skills=[],
        real_home=real_home,
    )
    assert projection is not None
    assert not (projection.path / "some_other_secret_file.txt").exists()


def test_unknown_host_returns_none(tmp_path: Path):
    projection = build_isolated_host_home(
        host_id="totally_unknown_host",
        run_id="run_x",
        loop_root=tmp_path,
        selected_skills=[_skill("a")],
    )
    assert projection is None


def test_cleanup_removes_projection_directory(tmp_path: Path):
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    projection = build_isolated_host_home(
        host_id="gemini",
        run_id="run_cleanup_test",
        loop_root=tmp_path,
        selected_skills=[_skill("temp-skill")],
        real_home=real_home,
    )
    assert projection is not None
    assert projection.path.exists()
    cleanup_host_home(projection)
    assert not projection.path.exists()


def test_cleanup_is_safe_when_already_removed(tmp_path: Path):
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    projection = build_isolated_host_home(
        host_id="gemini",
        run_id="run_double_cleanup",
        loop_root=tmp_path,
        selected_skills=[],
        real_home=real_home,
    )
    cleanup_host_home(projection)
    # Second cleanup on an already-removed dir must not raise.
    cleanup_host_home(projection)
    cleanup_host_home(None)


def test_projection_survives_rerun_with_same_run_id(tmp_path: Path):
    """Re-running skill selection for the same run_id (e.g. after a resume)
    must not accumulate stale skill files from a previous build."""
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    build_isolated_host_home(
        host_id="codex",
        run_id="run_rebuild",
        loop_root=tmp_path,
        selected_skills=[_skill("old-skill")],
        real_home=real_home,
    )
    projection2 = build_isolated_host_home(
        host_id="codex",
        run_id="run_rebuild",
        loop_root=tmp_path,
        selected_skills=[_skill("new-skill")],
        real_home=real_home,
    )
    names = sorted(p.name for p in (projection2.path / "skills").iterdir())
    assert names == ["new-skill"]
