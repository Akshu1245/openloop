"""Krater workspace helpers for isolated agent packages."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from uloop.models import HostTask, RunRecord
from uloop.prompts.compiler import compile_prompt


@dataclass
class KraterWorkspace:
    root: Path
    run_id: str

    @property
    def package_dir(self) -> Path:
        return self.root / ".loop" / "runs" / self.run_id / "krater"

    def ensure(self) -> Path:
        self.package_dir.mkdir(parents=True, exist_ok=True)
        return self.package_dir


def write_prompt_package(root: Path, task: HostTask, extra: dict[str, Any] | None = None) -> Path:
    ws = KraterWorkspace(root=root, run_id=task.run_id)
    pkg_dir = ws.ensure()
    prompt = compile_prompt(task)
    (pkg_dir / "PROMPT.md").write_text(prompt, encoding="utf-8")
    manifest = {
        "type": "uloop.krater.prompt_package",
        "version": 1,
        "run_id": task.run_id,
        "phase": task.phase.value,
        "goal_summary": task.goal_summary,
        "bounded_task": task.bounded_task,
        "success_criteria": task.success_criteria,
        "worktree": task.worktree_path,
        "api_adapter": {
            "kind": "scaffold",
            "enabled": False,
            "notes": "Disabled until configured with documented endpoints. No cookie scraping.",
        },
        "extra": extra or {},
    }
    path = pkg_dir / "package.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def export_krater_package(root: Path, run: RunRecord) -> Path:
    pkg = root / ".loop" / "runs" / run.run_id / "krater"
    pkg.mkdir(parents=True, exist_ok=True)
    goal = run.goal
    acceptance = "\n".join(f"- {a}" for a in run.acceptance) or "- (none)"
    current = (run.plan[min(2, len(run.plan) - 1)] if run.plan else run.goal)
    failures = run.metadata.get("verification") or {}
    design_ctx = ""
    design_md = root / "DESIGN.md"
    if design_md.exists():
        design_ctx = design_md.read_text(encoding="utf-8", errors="replace")[:6000]
    (pkg / "KRATER_PROMPT.md").write_text(
        f"# Krater Prompt\n\nRun `{run.run_id}`\n\n## Goal\n{goal}\n\n## Current task\n{current}\n",
        encoding="utf-8",
    )
    (pkg / "GOAL.md").write_text(goal + "\n", encoding="utf-8")
    (pkg / "ACCEPTANCE.md").write_text(acceptance + "\n", encoding="utf-8")
    (pkg / "CURRENT_TASK.md").write_text(str(current) + "\n", encoding="utf-8")
    (pkg / "PROJECT_CONTEXT.md").write_text(
        json.dumps(
            {
                "stack": run.metadata.get("stack"),
                "skills": run.metadata.get("skills"),
                "host": run.host_id,
                "model": run.model,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (pkg / "DESIGN_CONTEXT.md").write_text(design_ctx or "(no DESIGN.md yet)\n", encoding="utf-8")
    (pkg / "VERIFIED_FAILURES.md").write_text(
        json.dumps(failures, indent=2)[:8000],
        encoding="utf-8",
    )
    expected = {
        "status": ["completed", "blocked", "needs_input"],
        "changed_files": [],
        "commands_run": [],
        "notes": "",
    }
    (pkg / "EXPECTED_OUTPUT.json").write_text(json.dumps(expected, indent=2), encoding="utf-8")
    (pkg / "MANIFEST.json").write_text(
        json.dumps(
            {
                "type": "uloop.krater.export",
                "run_id": run.run_id,
                "api_adapter_enabled": False,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return pkg


def import_krater_result(root: Path, run_id: str, result_path: Path) -> dict[str, Any]:
    dest = root / ".loop" / "runs" / run_id / "krater" / "RESULT_IMPORT.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any]
    if result_path.is_dir():
        # Prefer EXPECTED_OUTPUT.json or RESULT.json
        for name in ("RESULT.json", "EXPECTED_OUTPUT.json", "output.json"):
            cand = result_path / name
            if cand.exists():
                data = json.loads(cand.read_text(encoding="utf-8"))
                break
        else:
            data = {"imported_dir": str(result_path), "files": [p.name for p in result_path.iterdir()]}
    else:
        text = result_path.read_text(encoding="utf-8")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"raw": text[:20000]}
    dest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    # Mark host done so resume can continue
    done = root / ".loop" / "runs" / run_id / "HOST_DONE.json"
    done.write_text(json.dumps({"state": "done", "source": "krater_import", "result": str(dest)}), encoding="utf-8")
    return data
