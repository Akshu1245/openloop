"""Final run reports and human-readable STATE.md."""

from __future__ import annotations

import json
from pathlib import Path

from uloop.models import RunRecord


def _fmt_criterion(passed: bool | None) -> str:
    if passed is True:
        return "PASS"
    if passed is False:
        return "FAIL"
    return "PENDING"


def write_report(project_root: Path, run: RunRecord) -> Path:
    run_dir = project_root / ".loop" / "runs" / run.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "REPORT.md"
    lines = [
        f"# Loop Report — `{run.run_id}`",
        "",
        f"**Status:** `{run.status.value}`",
        f"**Phase:** `{run.phase.value}`",
        f"**Host:** `{run.host_id}`",
        f"**Model:** `{run.model}`",
        f"**Strategy:** `{run.strategy.value}`",
        f"**Intelligence:** `{run.intelligence_mode.value}`",
        f"**Iteration:** {run.iteration}/{run.max_iterations}",
        "",
        "## Goal",
        run.goal,
        "",
        "## Goal completion",
        "",
        "These criteria determine whether the *goal* is done. Loop milestones are not proof of goal completion.",
        "",
    ]
    if run.goal_criteria:
        for c in run.goal_criteria:
            mark = _fmt_criterion(c.passed)
            req = "required" if c.required else "optional"
            lines.append(f"- [{mark}] ({req}, `{c.verifier}`) {c.description}")
    elif run.acceptance:
        for a in run.acceptance:
            lines.append(f"- {a}")
    else:
        lines.append("- (none)")

    lines += [
        "",
        "## Loop execution",
        "",
        "Control-plane / system milestones (informative only — never sufficient for goal completion).",
        "",
    ]
    if run.system_criteria:
        for c in run.system_criteria:
            mark = _fmt_criterion(c.passed)
            lines.append(f"- [{mark}] {c.description}")
    else:
        lines.append("- (none recorded)")

    lines += ["", "## Plan"]
    if run.plan:
        lines.extend(f"{i+1}. {p}" for i, p in enumerate(run.plan))
    else:
        lines.append("- (none)")

    lines += ["", "## Progress history"]
    if run.progress_history:
        for snap in run.progress_history:
            total = snap.acceptance_total or (
                snap.acceptance_passed + snap.acceptance_failed + snap.acceptance_pending
            )
            lines.append(
                f"- iter={snap.iteration} score={snap.score:.2f} "
                f"goal_acc={snap.acceptance_passed}/{total} "
                f"(pass={snap.acceptance_passed} fail={snap.acceptance_failed} "
                f"pending={snap.acceptance_pending}) "
                f"impl={'yes' if snap.implementation_changed else 'no'} "
                f"files={snap.changed_files} lines={snap.changed_lines}"
            )
    else:
        lines.append("- (none)")

    impl = (run.metadata or {}).get("implementation") or {}
    if impl:
        lines += [
            "",
            "## Implementation evidence",
            f"- implementation_changed: `{impl.get('implementation_changed')}`",
            f"- implementation_files: {impl.get('implementation_files') or []}",
            f"- administrative_files: {impl.get('administrative_files') or []}",
        ]

    if run.warnings:
        lines += ["", "## Warnings", *[f"- {w}" for w in run.warnings]]
    if run.error:
        lines += ["", "## Error", run.error]
    if run.worktree:
        lines += ["", f"**Worktree:** `{run.worktree}`"]
    if run.final_report_path:
        lines += ["", f"**Report path:** `{run.final_report_path}`"]
    prompt = run_dir / "NEXT_PROMPT.md"
    if prompt.exists():
        lines += ["", f"**Latest prompt:** `{prompt}`"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (run_dir / "REPORT.json").write_text(run.model_dump_json(indent=2), encoding="utf-8")
    run.final_report_path = str(path)
    return path


def write_state_md(project_root: Path, run: RunRecord | None, recent: list[RunRecord]) -> Path:
    path = project_root / ".loop" / "STATE.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Universal Loop STATE", ""]
    if run:
        lines += [
            "## Active / latest run",
            f"- id: `{run.run_id}`",
            f"- status: `{run.status.value}`",
            f"- phase: `{run.phase.value}`",
            f"- host: `{run.host_id}`",
            f"- model: `{run.model}`",
            f"- goal: {run.goal[:200]}",
            "",
        ]
    lines.append("## Recent runs")
    if not recent:
        lines.append("- (none)")
    for r in recent[:20]:
        lines.append(f"- `{r.run_id}` · {r.status.value} · {r.phase.value} · {r.goal[:80]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def append_runs_jsonl(project_root: Path, event: dict) -> Path:
    path = project_root / ".loop" / "runs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, default=str) + "\n")
    return path
