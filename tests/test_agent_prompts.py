"""
Quality gates for the bundled agent role definitions.

These exist because the original 12 roles all shared one ~280-character
boilerplate body with the purpose string swapped in — structurally valid,
but not actually expert guidance. These tests make that regression
detectable instead of invisible.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from uloop.agents.loader import bundled_agents_dir, load_agent_registry

EXPECTED_ROLES = {
    "aeo_agent",
    "content_agent",
    "frontend_engineer",
    "release_manager",
    "requirements_analyst",
    "research_agent",
    "reviewer_agent",
    "security_agent",
    "seo_agent",
    "software_architect",
    "testing_agent",
    "ui_designer",
}

MIN_PROMPT_CHARS = 800


@pytest.fixture
def registry(tmp_path: Path):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    return load_agent_registry(tmp_path)


def test_all_expected_roles_present(registry):
    names = {agent.name for agent in registry.list()}
    assert names == EXPECTED_ROLES


def test_every_prompt_has_real_substance(registry):
    for agent in registry.list():
        assert len(agent.system_prompt) >= MIN_PROMPT_CHARS, (
            f"{agent.name} prompt is {len(agent.system_prompt)} chars — "
            "likely regressed to boilerplate"
        )


def test_prompts_are_distinct(registry):
    prompts = [agent.system_prompt for agent in registry.list()]
    assert len(set(prompts)) == len(prompts), "agent prompts must not share one template body"


def test_every_prompt_has_operating_procedure_and_output_contract(registry):
    for agent in registry.list():
        assert "## Operating procedure" in agent.system_prompt, agent.name
        assert "## Output contract" in agent.system_prompt, agent.name
        assert "## Refuse to" in agent.system_prompt, agent.name


def test_every_prompt_carries_anti_fabrication_rule(registry):
    """No agent may invent client facts — this is the single most
    important safety property for client deliverable work."""
    for agent in registry.list():
        assert "Never invent client facts" in agent.system_prompt, agent.name


def test_every_prompt_carries_originality_rule(registry):
    for agent in registry.list():
        assert "Original work only" in agent.system_prompt, agent.name


def test_every_prompt_forbids_unverified_completion(registry):
    for agent in registry.list():
        assert "No unverified completion claims" in agent.system_prompt, agent.name


def test_reviewer_is_independent_and_skeptical(registry):
    reviewer = registry.get("reviewer_agent")
    assert "skeptical" in reviewer.system_prompt.lower()
    assert "did not build" in reviewer.system_prompt.lower()
    assert "approve own unsupported work" in reviewer.forbidden_actions


def test_seo_agent_makes_no_ranking_promises(registry):
    seo = registry.get("seo_agent")
    # Normalize whitespace: the prompt is hard-wrapped, so a literal
    # substring match would break on the line break inside the phrase.
    normalized = " ".join(seo.system_prompt.lower().split())
    assert "never promise rankings" in normalized
    assert "false ranking claims" in seo.forbidden_actions


def test_content_agent_blocks_invented_credentials(registry):
    content = registry.get("content_agent")
    assert "CLIENT TO CONFIRM" in content.system_prompt
    lowered = " ".join(content.system_prompt.lower().split())
    assert "invent credentials" in lowered


def test_security_agent_is_defensive_only(registry):
    security = registry.get("security_agent")
    lowered = " ".join(security.system_prompt.lower().split())
    assert "defensive review only" in lowered
    assert "exploits" in lowered  # explicitly refused


def test_bundled_definitions_parse_from_source_dir():
    """The shipped files themselves must be valid, not just the copies
    materialized into a project."""
    files = sorted(bundled_agents_dir().glob("*.md"))
    assert {f.stem for f in files} == EXPECTED_ROLES
    for path in files:
        text = path.read_text(encoding="utf-8-sig")
        assert text.startswith("---"), path
        assert len(text.split("---", 2)) == 3, path
