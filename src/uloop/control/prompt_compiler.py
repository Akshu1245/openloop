"""Bounded execution and repair prompt compilation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from uloop.models import HostTask, Phase, RunRecord, VerificationResult
from uloop.prompts.compiler import compile_prompt, write_next_prompt


def compile_execution_prompt(task: HostTask) -> str:
    return compile_prompt(task)


def write_execution_prompt(project_root: Path, task: HostTask) -> Path:
    run_dir = project_root / ".loop" / "runs" / task.run_id
    return write_next_prompt(run_dir, task)


def compile_repair_prompt(
    run: RunRecord,
    verification: VerificationResult,
    *,
    allowed_files: list[str] | None = None,
    prohibited_files: list[str] | None = None,
    command_output: str | None = None,
) -> str:
    failing = verification.failures or ["unspecified_verification_failure"]
    git = (verification.checks or {}).get("git") or {}
    affected = list(git.get("changed_files") or [])[:40]
    allowed = allowed_files or affected or ["(minimal necessary files only)"]
    prohibited = prohibited_files or [
        ".env",
        "package.json",
        "pyproject.toml",
        "tsconfig.json",
        "existing test assertions (do not weaken)",
    ]
    still_failing_acc = [
        c for c in run.acceptance if not str(c).lower().startswith("file:") or True
    ]
    # Prefer acceptance criteria marked failed in checks
    acc = (verification.checks or {}).get("acceptance") or {}
    lines = [
        "# Universal Loop — Bounded Repair Prompt",
        "",
        f"**Run ID:** `{run.run_id}`",
        f"**Phase:** `{Phase.REPAIR_OR_ESCALATE.value}`",
        f"**Iteration:** `{run.iteration}`",
        "",
        "## Bounded task",
        "Repair only the failing checks listed below. Do not expand scope.",
        "",
        "## Exact failing checks",
    ]
    lines.extend(f"- {f}" for f in failing)
    if verification.anti_cheat_violations:
        lines += ["", "## Anti-cheating violations (must reverse/fix)"]
        lines.extend(f"- {v}" for v in verification.anti_cheat_violations)

    lines += ["", "## Affected files (from git evidence)"]
    if affected:
        lines.extend(f"- `{f}`" for f in affected)
    else:
        lines.append("- (none detected yet)")

    lines += ["", "## Allowed files"]
    lines.extend(f"- `{f}`" if not f.startswith("(") else f"- {f}" for f in allowed)

    lines += ["", "## Do not modify"]
    lines.extend(f"- `{f}`" if "/" in f or "\\" in f or f.startswith(".") else f"- {f}" for f in prohibited)

    lines += [
        "",
        "## Anti-cheating restrictions",
        "- Do not delete, skip, or weaken tests",
        "- Do not disable strict type checking or add broad lint suppressions",
        "- Do not swallow exceptions or hide command failures",
        "- Do not hard-code values solely to pass tests",
        "- Do not alter acceptance criteria",
        "",
        "## Acceptance criteria still tracked",
    ]
    if run.acceptance:
        lines.extend(f"- {a}" for a in run.acceptance)
    else:
        lines.append("- (none declared)")

    if command_output:
        lines += ["", "## Relevant command output (truncated)", "```", command_output[:4000], "```"]

    # Attach truncated check details
    detail_bits: list[str] = []
    for key, val in (verification.checks or {}).items():
        if key in ("git",):
            continue
        detail_bits.append(f"{key}: {val}")
    if detail_bits:
        lines += ["", "## Verification details", *[f"- {b}" for b in detail_bits[:30]]]

    lines += [
        "",
        "## Required evidence",
        "- Commands re-run with exit 0 for previously failing checks",
        "- Minimal git diff limited to allowed files",
        "",
        "## Success criteria",
        "- Previously failing checks now pass",
        "- No new anti-cheating violations",
        "- No unrelated files changed",
        "",
        "## Stop condition",
        "Stop when failing checks are resolved or you are blocked. Do not claim success without evidence.",
        "",
        f"_acceptance_meta: passed={acc.get('passed')} failed={acc.get('failed')} tracked={len(still_failing_acc)}_",
        "",
    ]
    return "\n".join(lines)


def write_repair_prompt(
    project_root: Path,
    run: RunRecord,
    verification: VerificationResult,
    **kwargs: Any,
) -> Path:
    run_dir = project_root / ".loop" / "runs" / run.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    text = compile_repair_prompt(run, verification, **kwargs)
    path = run_dir / "NEXT_PROMPT.md"
    path.write_text(text, encoding="utf-8")
    hist = run_dir / "prompts"
    hist.mkdir(exist_ok=True)
    (hist / f"REPAIR_{run.iteration}.md").write_text(text, encoding="utf-8")
    return path
