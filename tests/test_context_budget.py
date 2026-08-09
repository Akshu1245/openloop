"""Prompt token budget + ledger auto-eviction."""

from __future__ import annotations

from pathlib import Path

from uloop.context.budget import (
    DEFAULT_MAX_PROMPT_TOKENS,
    MIN_PROMPT_TOKENS,
    enforce_prompt_budget,
    estimate_tokens,
    resolve_max_prompt_tokens,
)
from uloop.context.variables import ContextLedger
from uloop.models import HostTask, Phase
from uloop.prompts.compiler import compile_prompt_budgeted, write_next_prompt


def _task(**kw) -> HostTask:
    base: dict = {
        "run_id": "run_test",
        "phase": Phase.BOUNDED_EXECUTION,
        "goal_summary": "Ship the token budget",
        "bounded_task": "Add a prompt budget gate",
        "success_criteria": ["tests pass"],
    }
    base.update(kw)
    return HostTask(**base)


def test_estimate_tokens_errs_high() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 400) >= 100


def test_resolve_respects_env_and_floor(monkeypatch) -> None:
    monkeypatch.delenv("ULOOP_MAX_PROMPT_TOKENS", raising=False)
    assert resolve_max_prompt_tokens() == DEFAULT_MAX_PROMPT_TOKENS
    assert resolve_max_prompt_tokens(10) == MIN_PROMPT_TOKENS
    monkeypatch.setenv("ULOOP_MAX_PROMPT_TOKENS", "5000")
    assert resolve_max_prompt_tokens(99_000) == 5000


def test_under_budget_is_untouched() -> None:
    prompt = "# small\n\n## Goal summary\nhi\n"
    out, report = enforce_prompt_budget(prompt, 10_000)
    assert out == prompt
    assert report.within_budget and not report.trims


def test_invariant_sections_survive_trimming() -> None:
    task = _task(
        context_index="\n".join(f"- `@ctx:var{i}` — huge artifact {i}" for i in range(4000)),
        project_facts=[f"fact {i}" for i in range(2000)],
    )
    prompt, report = compile_prompt_budgeted(task, max_tokens=MIN_PROMPT_TOKENS)
    assert report.tokens_after <= report.max_tokens
    assert report.tokens_saved > 0
    assert "## Bounded task (do only this)" in prompt
    assert "## Exact success criteria" in prompt
    assert "## Stop condition" in prompt
    trimmed = {t.section for t in report.trims}
    assert "Stored context variables" in trimmed


def test_trims_are_visible_in_the_prompt() -> None:
    task = _task(context_block="x " * 60_000)
    prompt, report = compile_prompt_budgeted(task, max_tokens=MIN_PROMPT_TOKENS)
    assert report.trims
    assert "uloop:" in prompt  # a trim marker is always left behind


def test_write_next_prompt_emits_budget_evidence(tmp_path: Path) -> None:
    path = write_next_prompt(tmp_path, _task(), max_tokens=MIN_PROMPT_TOKENS)
    assert path.exists()
    report = tmp_path / "prompt_budget.json"
    assert report.exists()
    assert '"max_tokens"' in report.read_text()


def test_ledger_evicts_on_write(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ULOOP_CONTEXT_LEDGER_BYTES", str(200 * 1024))
    ledger = ContextLedger(tmp_path)
    for i in range(6):
        ledger.put(f"blob{i}", "y" * 90_000)
    assert ledger.total_bytes() <= 200 * 1024 + 90_000
    names = [v.name for v in ledger.list()]
    assert "blob5" in names  # newest write is never the eviction victim
    assert "blob0" not in names
