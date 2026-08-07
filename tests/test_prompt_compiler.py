from __future__ import annotations

from uloop.models import HostTask, Phase
from uloop.prompts.compiler import compile_prompt


def _task(**overrides) -> HostTask:
    base = {
        "run_id": "run_prompt_test",
        "phase": Phase.BOUNDED_EXECUTION,
        "goal_summary": "Implement the thing",
        "bounded_task": "Do exactly this bounded task",
    }
    base.update(overrides)
    return HostTask(**base)


def test_compile_prompt_with_allowed_files_does_not_crash():
    """
    Regression test: compile_prompt previously raised NameError
    ("name 'f' is not defined") whenever task.allowed_files was non-empty,
    because prompts/compiler.py referenced an undefined `f` outside any
    comprehension. This is the exact function used to generate
    NEXT_PROMPT.md for every host on every run/iteration, so the bug was
    a full crash of prompt generation, not a cosmetic issue.
    """
    task = _task(allowed_files=["src/uloop/hosts/gemini.py", "tests/test_gemini_env.py"])
    prompt = compile_prompt(task)
    assert "## Allowed files" in prompt
    assert "- `src/uloop/hosts/gemini.py`" in prompt
    assert "- `tests/test_gemini_env.py`" in prompt
    # Must not fall through to the "no files" placeholder when files are given.
    assert "(project files as needed, prefer minimal scope)" not in prompt


def test_compile_prompt_without_allowed_files_uses_placeholder():
    task = _task(allowed_files=[])
    prompt = compile_prompt(task)
    assert "## Allowed files" in prompt
    assert "(project files as needed, prefer minimal scope)" in prompt


def test_compile_prompt_with_prohibited_files():
    task = _task(prohibited_files=[".env", "secrets/prod.json"])
    prompt = compile_prompt(task)
    assert "- `.env`" in prompt
    assert "- `secrets/prod.json`" in prompt


def test_compile_prompt_without_prohibited_files_uses_default_warning():
    task = _task(prohibited_files=[])
    prompt = compile_prompt(task)
    assert "Secrets, `.env`, credential stores, unrelated repos" in prompt


def test_compile_prompt_with_success_criteria():
    task = _task(success_criteria=["All tests pass", "No lint errors"])
    prompt = compile_prompt(task)
    assert "- All tests pass" in prompt
    assert "- No lint errors" in prompt
