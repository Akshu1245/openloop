"""OpenLoop CLI — `loop` entry point."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from uloop import __version__
from uloop.agents import load_agent_registry
from uloop.config import load_config, write_default_config
from uloop.context.budget import estimate_tokens, resolve_max_prompt_tokens
from uloop.context.files import (
    compose_context_block,
    load_context_files,
    select_context_files,
    write_context_file,
)
from uloop.context.learn import apply_edits, propose_edits, read_journal, revert_last
from uloop.context.variables import ContextLedger
from uloop.control.engine import LoopEngine
from uloop.control.reporting import write_report
from uloop.evolution.engine import EvolutionEngine, EvolutionError
from uloop.hosts.registry import detect_all
from uloop.integrations import integration_catalog
from uloop.krater.workspace import export_krater_package, import_krater_result
from uloop.models import AutonomyLevel, FinalStatus, Strategy
from uloop.orchestration import JobDispatcher, JobStatus, JobStore, LoopBrain
from uloop.orchestration.models import ProjectBrief
from uloop.orchestration.scheduler import DependencyScheduler
from uloop.readiness.score import compute_readiness
from uloop.skills.loader import load_skills
from uloop.tools import get_registry

app = typer.Typer(
    name="loop",
    help="OpenLoop — host-native control, verification and evolution plane for AI coding agents.",
    no_args_is_help=True,
    add_completion=False,
)
design_app = typer.Typer(help="Design intelligence commands")
patterns_app = typer.Typer(help="Pattern library")
team_app = typer.Typer(help="Inspect editable specialized agent roles")
jobs_app = typer.Typer(help="Inspect and control durable multi-agent jobs")
context_app = typer.Typer(
    help="Context engineering — addressable artifacts and durable, evidence-backed project context"
)
graph_app = typer.Typer(
    help="Knowledge graph plane — map the project once, query it from any agent host"
)
evolve_app = typer.Typer(
    help="Evolution plane — stage, benchmark, promote, reject, and roll back learned behavior"
)
app.add_typer(design_app, name="design")
app.add_typer(patterns_app, name="patterns")
app.add_typer(team_app, name="team")
app.add_typer(jobs_app, name="jobs")
app.add_typer(context_app, name="context")
app.add_typer(graph_app, name="graph")
app.add_typer(evolve_app, name="evolve")

console = Console()
err_console = Console(stderr=True)

EXIT = {
    FinalStatus.COMPLETED: 0,
    FinalStatus.COMPLETED_WITH_WARNINGS: 0,
    FinalStatus.WAITING_FOR_HOST: 0,  # non-error: prompt package ready, awaiting host
    FinalStatus.APPROVAL_REQUIRED: 4,
    FinalStatus.BLOCKED_BY_HOST_CAPABILITY: 5,
    FinalStatus.BLOCKED_BY_MISSING_DEPENDENCY: 1,
    FinalStatus.BLOCKED_BY_VERIFICATION: 3,
    FinalStatus.BUDGET_EXCEEDED: 6,
    FinalStatus.NO_PROGRESS: 7,
    FinalStatus.CANCELLED: 8,
    FinalStatus.FAILED_SAFELY: 1,
    FinalStatus.RUNNING: 0,
    FinalStatus.PAUSED: 0,
}


def _root(path: Path | None) -> Path:
    return (path or Path.cwd()).resolve()


def _emit(data: Any, *, as_json: bool, quiet: bool = False) -> None:
    if as_json:
        console.print_json(json.dumps(data, default=str))
    elif not quiet:
        if isinstance(data, str):
            console.print(data)
        else:
            console.print(data)


def _pkg_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _version_callback(value: bool) -> None:
    if value:
        console.print(__version__)
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
    as_json: bool = typer.Option(False, "--json"),
    non_interactive: bool = typer.Option(False, "--non-interactive"),
    _version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Print the installed version and exit.",
    ),
) -> None:
    ctx.ensure_object(dict)
    ctx.obj.update(
        verbose=verbose,
        quiet=quiet,
        json=as_json,
        non_interactive=non_interactive,
    )


@app.command("version")
def version_cmd() -> None:
    console.print(__version__)


@app.command("init")
def init_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Initialize .loop/ in a project."""
    root = _root(path)
    loop_dir = root / ".loop"
    loop_dir.mkdir(parents=True, exist_ok=True)
    write_default_config(root)
    cfg = load_config(root)
    cfg.ensure_dirs()
    # Runtime state must never be committed. Ensure .gitignore has .loop/
    # (and the worktree lock file) so accidental `git add -A` cannot stage
    # SQLite WAL files and then block branch switches / merges.
    _ensure_loop_gitignore(root)
    # Copy default skills/patterns
    pkg = _pkg_root()
    for name in ("skills-source", "patterns", "design-catalog"):
        src = pkg / ".loop-defaults" / name
        dest = root / ".loop" / name
        if src.exists() and not dest.exists():
            shutil.copytree(src, dest)
        else:
            dest.mkdir(parents=True, exist_ok=True)
    (root / ".loop" / "STATE.md").write_text(
        "# OpenLoop STATE\n\n- initialized\n", encoding="utf-8"
    )
    _emit(
        {"ok": True, "root": str(root), "config": str(root / ".loop" / "config.yaml")},
        as_json=ctx.obj["json"],
        quiet=ctx.obj["quiet"],
    )
    if not ctx.obj["json"] and not ctx.obj["quiet"]:
        console.print(f"[green]Initialized[/green] {root / '.loop'}")
        console.print("Host-native mode default — no model API keys required.")


def _ensure_loop_gitignore(root: Path) -> None:
    """Append required ignore rules for loop runtime state if missing."""
    gitignore = root / ".gitignore"
    required = (".loop/", ".loop-write-lock")
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    missing = [line for line in required if line not in existing.splitlines()]
    if not missing:
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    block = prefix + "# OpenLoop runtime (auto-managed)\n" + "\n".join(missing) + "\n"
    with gitignore.open("a", encoding="utf-8") as fh:
        fh.write(block)


def _print_codex_doctor(report: Any, *, as_json: bool) -> None:
    payload = report.to_dict() if hasattr(report, "to_dict") else report
    if as_json:
        _emit(payload, as_json=True)
        return
    console.print("[bold]Codex host diagnosis[/bold]")
    console.print(f"  installed: {payload.get('binary_available')}")
    console.print(f"  version: {payload.get('version')}")
    console.print(f"  skill health ok: {payload.get('skills_ok')}")
    console.print(f"  model metadata ok: {payload.get('model_metadata_ok')}")
    console.print(f"  headless ready: {payload.get('headless_command_available')}")
    console.print(f"  auth status: {payload.get('authentication_valid')}")
    console.print(f"  environment valid: {payload.get('environment_valid')}")
    probes = payload.get("probes") or {}
    if probes.get("configured_model"):
        console.print(f"  configured model: {probes.get('configured_model')}")
    mode = "native-ready" if payload.get("native_execution_ready") else "fallback-only"
    console.print(f"  mode: {mode}")
    if payload.get("reason"):
        console.print(f"  reason: {payload.get('reason')}")
    if payload.get("recommended_action"):
        console.print(f"  recommended: {payload.get('recommended_action')}")
    skills = payload.get("skill_summary") or {}
    console.print(
        "  skills: "
        f"valid={skills.get('valid', 0)} repaired={skills.get('repaired', 0)} "
        f"invalid={skills.get('invalid', 0)} disabled={skills.get('disabled', 0)}"
    )
    changes = payload.get("changes") or []
    if changes:
        console.print(f"  changes: {len(changes)} path(s) (backups/patches; secrets omitted)")


def _print_gemini_doctor(report: Any, *, as_json: bool) -> None:
    payload = report.to_dict() if hasattr(report, "to_dict") else report
    if as_json:
        _emit(payload, as_json=True)
        return
    console.print("[bold]Gemini host diagnosis[/bold]")
    console.print(f"  installed: {payload.get('binary_available')}")
    console.print(f"  version: {payload.get('version')}")
    console.print(f"  executable: {payload.get('binary')}")
    console.print(f"  headless syntax: {payload.get('headless_syntax') or '(none)'}")
    console.print(f"  headless command available: {payload.get('headless_command_available')}")
    console.print(f"  headless probe ok: {payload.get('headless_probe_ok')}")
    console.print(f"  auth status: {payload.get('authentication_valid')}")
    console.print(f"  environment valid: {payload.get('environment_valid')}")
    probes = payload.get("probes") or {}
    if probes.get("configured_model"):
        console.print(f"  configured model: {probes.get('configured_model')}")
    mode = "native-ready" if payload.get("native_execution_ready") else "fallback-only"
    console.print(f"  mode: {mode}")
    if payload.get("reason"):
        console.print(f"  reason: {payload.get('reason')}")
    if payload.get("recommended_action"):
        console.print(f"  recommended: {payload.get('recommended_action')}")


@app.command("doctor")
def doctor_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    host: str | None = typer.Option(None, "--host", help="Host-specific diagnosis (codex|gemini)"),
    repair: bool = typer.Option(
        False, "--repair", help="Safely repair host env (skills + model cache) with backups"
    ),
) -> None:
    """Loop readiness diagnosis."""
    root = _root(path)
    if host:
        host_l = host.lower()
        import asyncio

        if host_l == "codex":
            from uloop.hosts.codex_env import diagnose_codex

            report = asyncio.run(diagnose_codex(repair=repair))
            _print_codex_doctor(report, as_json=ctx.obj["json"])
            raise typer.Exit(0 if report.native_execution_ready or report.environment_valid else 1)
        if host_l == "gemini":
            from uloop.hosts.gemini_env import diagnose_gemini

            report = asyncio.run(diagnose_gemini(deep=True, live_probe=True))
            _print_gemini_doctor(report, as_json=ctx.obj["json"])
            raise typer.Exit(0 if report.native_execution_ready or report.environment_valid else 1)
        console.print(f"[red]Unsupported --host {host}. Supported: codex, gemini[/red]")
        raise typer.Exit(2)

    report = compute_readiness(root)
    payload = {
        "score": report.score,
        "safe_autonomy": report.safe_autonomy,
        "categories": report.categories,
        "blockers": report.blockers,
        "warnings": report.warnings,
        "top_actions": report.top_actions,
    }
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
    else:
        console.print(f"[bold]Loop Readiness:[/bold] {report.score}/100")
        console.print(f"[bold]Safe autonomy:[/bold] {report.safe_autonomy}")
        table = Table("Category", "Score")
        for k, v in report.categories.items():
            table.add_row(k, str(v))
        console.print(table)
        if report.blockers:
            console.print("[red]Blockers:[/red]")
            for b in report.blockers:
                console.print(f"  - {b}")
        if report.warnings and ctx.obj["verbose"]:
            console.print("[yellow]Warnings:[/yellow]")
            for w in report.warnings:
                console.print(f"  - {w}")
        console.print("[bold]Top actions:[/bold]")
        for i, a in enumerate(report.top_actions, 1):
            console.print(f"  {i}. {a}")
    raise typer.Exit(1 if report.blockers else 0)


@app.command("audit")
def audit_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    host: str | None = typer.Option(None, "--host"),
    repair: bool = typer.Option(False, "--repair"),
) -> None:
    """Alias for readiness audit (doctor)."""
    doctor_cmd(ctx, path, host=host, repair=repair)


@app.command("install")
def install_cmd(
    ctx: typer.Context,
    host: str = typer.Option("auto", "--host"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Detect/configure a host. Does not install third-party CLIs."""
    root = _root(path)
    init_cmd(ctx, path)
    import asyncio

    results = asyncio.run(detect_all(root))
    rows = []
    for det, caps in results:
        rows.append(
            {
                "host": det.host_id,
                "available": det.available,
                "binary": det.binary,
                "version": det.version,
                "model": det.model,
                "non_interactive": caps.non_interactive,
            }
        )
    selected = host
    if host == "auto":
        for r in rows:
            if r["available"] and r["host"] not in ("mcp", "acp"):
                selected = r["host"]
                if r["host"] != "prompt_file":
                    break
    _emit({"selected": selected, "hosts": rows}, as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])
    if not ctx.obj["json"]:
        console.print(f"Selected host: [cyan]{selected}[/cyan] (model=inherited)")


@app.command("start")
def start_cmd(
    ctx: typer.Context,
    goal: str | None = typer.Option(None, "--goal"),
    host: str = typer.Option("auto", "--host"),
    strategy: str = typer.Option("native", "--strategy"),
    pattern: str | None = typer.Option(None, "--pattern"),
    count: int = typer.Option(1, "--count", help="Candidate count when strategy=candidates"),
    autonomy: str = typer.Option("L2", "--autonomy"),
    path: Path | None = typer.Option(None, "--path"),
    no_wait: bool = typer.Option(
        False,
        "--no-wait",
        help="Return immediately with waiting_for_host for prompt-file hosts (does not pretend host completed)",
    ),
    allow: list[str] = typer.Option(
        [], "--allow", help="Glob the run may write (repeatable); enforced by the surgical gate"
    ),
    dashboard: str | None = typer.Option(
        None,
        "--dashboard",
        help="Control-room base URL; streams phases/budgets and honours emergency stop",
        envvar="ULOOP_DASHBOARD_URL",
    ),
    dashboard_token: str | None = typer.Option(
        None,
        "--dashboard-token",
        help="Bearer token for the control room",
        envvar="ULOOP_DASHBOARD_TOKEN",
    ),
) -> None:
    """Start a loop run."""
    root = _root(path)
    if not (root / ".loop" / "config.yaml").exists():
        init_cmd(ctx, path)
    if not goal and pattern:
        pdir = _pkg_root() / ".loop-defaults" / "patterns" / pattern
        goal_file = pdir / "goal.txt"
        goal = (
            goal_file.read_text(encoding="utf-8").strip()
            if goal_file.exists()
            else f"Run pattern {pattern}"
        )
    if not goal:
        err_console.print("Error: --goal or --pattern required")
        raise typer.Exit(2)
    try:
        strat = Strategy(strategy)
    except ValueError:
        raise typer.Exit(2)
    try:
        auto = AutonomyLevel(autonomy)
    except ValueError:
        raise typer.Exit(2)

    if strat == Strategy.CANDIDATES and count > 1:
        runs = []
        for i in range(count):
            engine = LoopEngine.from_root(root)
            run = engine.start(
                f"{goal} (candidate {i + 1}/{count})",
                host=host,
                strategy=strat,
                pattern=pattern,
                autonomy=auto,
                wait_for_host=not no_wait and not ctx.obj["non_interactive"],
                allowed_files=list(allow),
                dashboard=dashboard,
                dashboard_token=dashboard_token,
            )
            runs.append(run.run_id)
        _emit(
            {"candidates": runs, "note": "No auto-merge; approve explicitly"},
            as_json=ctx.obj["json"],
        )
        raise typer.Exit(0)

    engine = LoopEngine.from_root(root)
    wait = not no_wait and not ctx.obj["non_interactive"]
    # For first-run UX: with --non-interactive, complete control-plane through pause or report
    run = engine.start(
        goal,
        host=host,
        strategy=strat,
        pattern=pattern,
        autonomy=auto,
        wait_for_host=wait,
        allowed_files=list(allow),
        dashboard=dashboard,
        dashboard_token=dashboard_token,
    )
    payload = {
        "run_id": run.run_id,
        "status": run.status.value,
        "phase": run.phase.value,
        "host": run.host_id,
        "model": run.model,
        "prompt": run.metadata.get("prompt_path"),
        "report": run.final_report_path,
    }
    _emit(payload, as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])
    if not ctx.obj["json"] and not ctx.obj["quiet"]:
        console.print(f"Run [cyan]{run.run_id}[/cyan] -> {run.status.value} @ {run.phase.value}")
        if run.metadata.get("prompt_path"):
            console.print(f"Prompt: {run.metadata['prompt_path']}")
    raise typer.Exit(EXIT.get(run.status, 1))


@app.command("status")
def status_cmd(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    engine = LoopEngine.from_root(_root(path))
    if run_id:
        run = engine.store.get_run(run_id)
        if not run:
            raise typer.Exit(2)
        _emit(json.loads(run.model_dump_json()), as_json=ctx.obj["json"] or True)
    else:
        runs = engine.store.list_runs(20)
        data = [
            {
                "run_id": r.run_id,
                "status": r.status.value,
                "phase": r.phase.value,
                "goal": r.goal[:80],
            }
            for r in runs
        ]
        _emit(data, as_json=ctx.obj["json"] or True)


@app.command("inspect")
def inspect_cmd(
    ctx: typer.Context,
    run_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    status_cmd(ctx, run_id, path)


@app.command("verify")
def verify_cmd(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    from uloop.verify.runners import run_verification

    root = _root(path)
    cfg = load_config(root)
    engine = LoopEngine.from_root(root)
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    acceptance = run.acceptance if run else []
    evidence = root / ".loop" / "evidence" / (run.run_id if run else "adhoc")
    result = run_verification(root, evidence, cfg.verify, acceptance=acceptance)
    _emit(json.loads(result.model_dump_json()), as_json=True)
    raise typer.Exit(0 if result.ok else 3)


@app.command("review")
def review_cmd(
    ctx: typer.Context,
    run_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.store.get_run(run_id)
    if not run:
        raise typer.Exit(2)
    _emit(
        {"critic": run.metadata.get("critic"), "verification": run.metadata.get("verification")},
        as_json=True,
    )


@app.command("pause")
def pause_cmd(
    run_id: str = typer.Argument(...), path: Path | None = typer.Option(None, "--path")
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.pause(run_id)
    console.print(run.status.value)
    raise typer.Exit(0)


@app.command("resume")
def resume_cmd(
    ctx: typer.Context,
    run_id: str = typer.Argument(...),
    host_done: bool = typer.Option(False, "--host-done"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.resume(run_id, host_done=host_done)
    _emit(
        {"run_id": run.run_id, "status": run.status.value, "phase": run.phase.value},
        as_json=ctx.obj["json"],
    )
    raise typer.Exit(EXIT.get(run.status, 1))


@app.command("approve")
def approve_cmd(
    run_id: str = typer.Argument(...), path: Path | None = typer.Option(None, "--path")
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.approve(run_id)
    console.print(run.status.value)
    raise typer.Exit(EXIT.get(run.status, 0))


@app.command("reject")
def reject_cmd(
    run_id: str = typer.Argument(...), path: Path | None = typer.Option(None, "--path")
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.reject(run_id)
    console.print(run.status.value)
    raise typer.Exit(8)


@app.command("cancel")
def cancel_cmd(
    run_id: str = typer.Argument(...), path: Path | None = typer.Option(None, "--path")
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.cancel(run_id)
    console.print(run.status.value)
    raise typer.Exit(8)


@app.command("report")
def report_cmd(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    root = _root(path)
    engine = LoopEngine.from_root(root)
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    if not run:
        raise typer.Exit(2)
    p = write_report(root, run)
    engine.store.save_run(run)
    if ctx.obj["json"]:
        _emit({"report": str(p)}, as_json=True)
    else:
        console.print(p.read_text(encoding="utf-8"))


@app.command("cost")
def cost_cmd(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    engine = LoopEngine.from_root(_root(path))
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    if not run:
        raise typer.Exit(2)
    host_res = run.metadata.get("last_host_result") or {}
    _emit(
        {
            "run_id": run.run_id,
            "cost_usd": host_res.get("cost_usd"),
            "cost_source": host_res.get("cost_source", "unavailable"),
            "tokens_in": host_res.get("tokens_in"),
            "tokens_out": host_res.get("tokens_out"),
            "iterations": run.iteration,
            "note": "Never invent exact costs; unavailable means host did not report.",
        },
        as_json=True,
    )


agents_app = typer.Typer(help="Detect and inspect coding-agent hosts", invoke_without_command=True)
app.add_typer(agents_app, name="agents")


@agents_app.callback(invoke_without_command=True)
def agents_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    import asyncio

    root = _root(path)
    results = asyncio.run(detect_all(root))
    rows = []
    for det, caps in results:
        rows.append(
            {
                "host": det.host_id,
                "available": det.available,
                "binary": det.binary,
                "version": det.version,
                "model": det.model,
                "notes": det.notes,
                "ambiguity": det.ambiguity,
                "capabilities": caps.model_dump(),
            }
        )
    _emit(rows, as_json=ctx.obj["json"] or True)


@agents_app.command("inspect")
def agents_inspect_cmd(
    ctx: typer.Context,
    host: str = typer.Argument(..., help="Host id (e.g. codex)"),
    path: Path | None = typer.Option(None, "--path"),
    repair: bool = typer.Option(False, "--repair"),
) -> None:
    """Deep inspection for a single host."""
    import asyncio

    root = _root(path)
    host_l = host.lower()
    if host_l == "codex":
        from uloop.hosts.codex_env import diagnose_codex

        report = asyncio.run(diagnose_codex(repair=repair))
        _print_codex_doctor(report, as_json=ctx.obj["json"] or True)
        raise typer.Exit(0 if report.binary_available else 1)
    if host_l == "gemini":
        from uloop.hosts.gemini_env import diagnose_gemini

        report = asyncio.run(diagnose_gemini(deep=True, live_probe=True))
        _print_gemini_doctor(report, as_json=ctx.obj["json"] or True)
        raise typer.Exit(0 if report.binary_available else 1)

    results = asyncio.run(detect_all(root))
    for det, caps in results:
        if det.host_id == host_l:
            _emit(
                {
                    "host": det.host_id,
                    "available": det.available,
                    "binary": det.binary,
                    "version": det.version,
                    "model": det.model,
                    "notes": det.notes,
                    "ambiguity": det.ambiguity,
                    "capabilities": caps.model_dump(),
                },
                as_json=True,
            )
            raise typer.Exit(0 if det.available else 1)
    console.print(f"[red]Unknown host: {host}[/red]")
    raise typer.Exit(2)


@app.command("skills")
def skills_cmd(ctx: typer.Context, path: Path | None = typer.Option(None, "--path")) -> None:
    root = _root(path)
    skills = load_skills(root / ".loop" / "skills-source")
    if not skills:
        skills = load_skills(_pkg_root() / ".loop-defaults" / "skills-source")
    _emit(
        [
            {
                "name": s.name,
                "description": s.description,
                "version": s.version,
                "author": s.author,
                "license": s.license,
                "tags": s.tags,
                "triggers": s.triggers,
                "path": str(s.path),
                "tools": s.allowed_tools,
            }
            for s in skills
        ],
        as_json=True,
    )


# --------------------------------------------------------------------------- #
# Evolution plane                                                             #
# --------------------------------------------------------------------------- #


def _evolution_payload(candidate: Any) -> dict[str, Any]:
    data = candidate.model_dump(mode="json")
    evaluation = candidate.evaluation
    data["benchmark_gate_passed"] = candidate.benchmark_gate_passed
    if evaluation is not None:
        data["baseline_rate"] = round(evaluation.baseline_rate, 4)
        data["candidate_rate"] = round(evaluation.candidate_rate, 4)
    return data


@evolve_app.command("status")
def evolve_status(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show the evolution queue and promotion policy."""
    _emit(EvolutionEngine(_root(path)).summary(), as_json=True)


@evolve_app.command("list")
def evolve_list(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """List evolution candidates, newest first."""
    engine = EvolutionEngine(_root(path))
    _emit([_evolution_payload(item) for item in engine.list()], as_json=True)


@evolve_app.command("show")
def evolve_show(
    ctx: typer.Context,
    candidate_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Inspect one candidate including provenance, safety, and benchmark state."""
    try:
        candidate = EvolutionEngine(_root(path)).get(candidate_id)
    except EvolutionError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit(_evolution_payload(candidate), as_json=True)


@evolve_app.command("propose")
def evolve_propose(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None, help="Verified run (default: latest)"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Derive candidates from deterministic evidence in a verified run."""
    root = _root(path)
    loop = LoopEngine.from_root(root)
    run = loop.store.get_run(run_id) if run_id else (loop.store.list_runs(1) or [None])[0]
    if run is None:
        err_console.print("[red]No run found.[/red]")
        raise typer.Exit(2)
    candidates = EvolutionEngine(root).propose_from_run(run)
    payload = {
        "run_id": run.run_id,
        "candidates": [_evolution_payload(item) for item in candidates],
    }
    if not candidates:
        payload["reason"] = "run is not deterministically verified or contains no reusable evidence"
    _emit(payload, as_json=True)


@evolve_app.command("stage-skill")
def evolve_stage_skill(
    ctx: typer.Context,
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Stage an operator-provided SKILL.md; staging never activates it."""
    try:
        candidate = EvolutionEngine(_root(path)).stage_skill(file)
    except EvolutionError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit(_evolution_payload(candidate), as_json=True)


@evolve_app.command("evaluate")
def evolve_evaluate(
    ctx: typer.Context,
    candidate_id: str = typer.Argument(...),
    baseline_passed: int = typer.Option(..., "--baseline-passed", min=0),
    baseline_total: int = typer.Option(..., "--baseline-total", min=1),
    candidate_passed: int = typer.Option(..., "--candidate-passed", min=0),
    candidate_total: int = typer.Option(..., "--candidate-total", min=1),
    regressions: int = typer.Option(0, "--regressions", min=0),
    evidence: list[str] = typer.Option([], "--evidence", help="Repeatable benchmark evidence path"),
    notes: str = typer.Option("", "--notes"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Attach comparative benchmark evidence to a candidate."""
    try:
        candidate = EvolutionEngine(_root(path)).record_evaluation(
            candidate_id,
            baseline_passed=baseline_passed,
            baseline_total=baseline_total,
            candidate_passed=candidate_passed,
            candidate_total=candidate_total,
            regressions=regressions,
            evidence=list(evidence),
            notes=notes,
        )
    except (EvolutionError, ValueError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit(_evolution_payload(candidate), as_json=True)


@evolve_app.command("promote")
def evolve_promote(
    ctx: typer.Context,
    candidate_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Activate a safety-clean candidate that beat its baseline."""
    non_interactive = bool(ctx.obj and ctx.obj.get("non_interactive"))
    if not yes and not non_interactive and not typer.confirm(
        f"Promote {candidate_id} into active project behavior?", default=False
    ):
        raise typer.Exit(0)
    try:
        candidate = EvolutionEngine(_root(path)).promote(candidate_id)
    except EvolutionError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(3) from exc
    _emit(_evolution_payload(candidate), as_json=True)


@evolve_app.command("reject")
def evolve_reject(
    ctx: typer.Context,
    candidate_id: str = typer.Argument(...),
    reason: str = typer.Option("", "--reason"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Reject a candidate without deleting its provenance."""
    try:
        candidate = EvolutionEngine(_root(path)).reject(candidate_id, reason=reason)
    except EvolutionError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit(_evolution_payload(candidate), as_json=True)


@evolve_app.command("rollback")
def evolve_rollback(
    ctx: typer.Context,
    candidate_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Restore the exact artifact that existed before candidate promotion."""
    non_interactive = bool(ctx.obj and ctx.obj.get("non_interactive"))
    if not yes and not non_interactive and not typer.confirm(
        f"Roll back {candidate_id}?", default=False
    ):
        raise typer.Exit(0)
    try:
        candidate = EvolutionEngine(_root(path)).rollback(candidate_id)
    except EvolutionError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(3) from exc
    _emit(_evolution_payload(candidate), as_json=True)


# --------------------------------------------------------------------------- #
# Context engineering                                                         #
# --------------------------------------------------------------------------- #
# Two abstractions, both deterministic and host-native:
#   * context as a variable — store an artifact once, address it as @ctx:name,
#     and slice it on demand instead of pasting it into every prompt.
#   * durable context files — project-local notes that improve only through
#     small, journalled, evidence-backed edits.


@context_app.command("ls")
def context_ls(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """List stored context variables and durable context files."""
    root = _root(path)
    ledger = ContextLedger(root)
    variables = ledger.list()
    files = load_context_files(root)
    payload = {
        "variables": [v.to_dict() for v in variables],
        "variables_total_bytes": ledger.total_bytes(),
        "files": [
            {
                "name": f.name,
                "kind": f.kind,
                "confidence": round(f.confidence, 3),
                "scope": f.scope,
                "uses": f.uses,
                "evidence": f.evidence,
                "path": str(f.path),
            }
            for f in files
        ],
    }
    if ctx.obj and ctx.obj.get("json"):
        _emit(payload, as_json=True)
        return
    if variables:
        table = Table(title="Context variables (@ctx:name)")
        table.add_column("handle")
        table.add_column("lines", justify="right")
        table.add_column("size", justify="right")
        table.add_column("source")
        for var in variables:
            table.add_row(var.handle, str(var.lines), f"{var.bytes}", var.source or "-")
        console.print(table)
    else:
        console.print("[dim]No context variables stored.[/dim]")
    if files:
        table = Table(title="Durable context files")
        table.add_column("name")
        table.add_column("kind")
        table.add_column("confidence", justify="right")
        table.add_column("uses", justify="right")
        for item in files:
            table.add_row(item.name, item.kind, f"{item.confidence:.2f}", str(item.uses))
        console.print(table)
    else:
        console.print("[dim]No durable context files yet — they accrue from verified runs.[/dim]")


@context_app.command("put")
def context_put(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Variable name (becomes @ctx:name)"),
    file: Path | None = typer.Option(None, "--file", help="Read the value from this file"),
    value: str | None = typer.Option(None, "--value", help="Inline value"),
    tag: list[str] = typer.Option([], "--tag", help="Repeatable tag"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Store an artifact as an addressable context variable."""
    root = _root(path)
    ledger = ContextLedger(root)
    try:
        if file is not None:
            var = ledger.capture_file(file, name=name, tags=list(tag))
        elif value is not None:
            var = ledger.put(name, value, source="inline", tags=list(tag))
        else:
            import sys

            data = sys.stdin.read()
            if not data:
                err_console.print("[red]No value: pass --file, --value, or pipe on stdin.[/red]")
                raise typer.Exit(2)
            var = ledger.put(name, data, source="stdin", tags=list(tag))
    except (OSError, ValueError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit(var.to_dict(), as_json=True)


@context_app.command("peek")
def context_peek(
    ctx: typer.Context,
    name: str = typer.Argument(...),
    head: int | None = typer.Option(None, "--head", help="First N lines"),
    tail: int | None = typer.Option(None, "--tail", help="Last N lines"),
    lines: str | None = typer.Option(None, "--lines", help="Line range A:B"),
    grep: str | None = typer.Option(None, "--grep", help="Regex; prints matching lines"),
    context_lines: int = typer.Option(
        0, "--context", "-C", help="Lines of context around --grep hits"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Print a bounded slice of a context variable."""
    root = _root(path)
    ledger = ContextLedger(root)
    span: tuple[int, int] | None = None
    if lines:
        try:
            start, _, end = lines.partition(":")
            span = (int(start), int(end or start))
        except ValueError as exc:
            err_console.print("[red]--lines expects A:B (e.g. 120:180)[/red]")
            raise typer.Exit(2) from exc
    try:
        out = ledger.peek(
            name, head=head, tail=tail, lines=span, grep=grep, context_lines=context_lines
        )
    except KeyError:
        err_console.print(f"[red]Unknown context variable: {name}[/red]")
        raise typer.Exit(2) from None
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    console.print(out, highlight=False, markup=False)


@context_app.command("rm")
def context_rm(
    ctx: typer.Context,
    name: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Delete a context variable."""
    removed = ContextLedger(_root(path)).delete(name)
    _emit({"removed": removed, "name": name}, as_json=True)
    raise typer.Exit(0 if removed else 1)


@context_app.command("prune")
def context_prune(
    ctx: typer.Context,
    budget_mb: float = typer.Option(64.0, "--budget-mb", help="Ledger byte budget"),
    keep: int | None = typer.Option(None, "--keep", help="Keep only the N most recent"),
    max_age_days: float | None = typer.Option(None, "--max-age-days"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Evict the coldest context variables until the ledger fits its budget."""
    removed = ContextLedger(_root(path)).prune(
        budget_bytes=int(budget_mb * 1024 * 1024), keep=keep, max_age_days=max_age_days
    )
    _emit({"removed": removed, "count": len(removed)}, as_json=True)


@context_app.command("budget")
def context_budget(
    ctx: typer.Context,
    max_tokens: int | None = typer.Option(
        None, "--max-tokens", help="Override the prompt token ceiling"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show the context cost envelope: prompt token ceiling and ledger usage."""
    root = _root(path)
    ledger = ContextLedger(root)
    vars_ = ledger.list()
    limit = resolve_max_prompt_tokens(max_tokens)
    index_tokens = estimate_tokens(ledger.render_index())
    _emit(
        {
            "max_prompt_tokens": limit,
            "context_index_tokens": index_tokens,
            "index_share_pct": round(100 * index_tokens / limit, 2) if limit else 0.0,
            "ledger_vars": len(vars_),
            "ledger_bytes": ledger.total_bytes(),
            "ledger_budget_bytes": ledger.budget_bytes,
            # What inlining every artifact would have cost the window instead.
            "inline_tokens_avoided": sum(max(v.bytes // 4, 1) for v in vars_),
        },
        as_json=True,
    )


@context_app.command("add")
def context_add(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Context file name, e.g. test-invocation"),
    body: str = typer.Option(..., "--body", help="The note itself"),
    kind: str = typer.Option("note", "--kind", help="fact | instruction | note"),
    scope: list[str] = typer.Option([], "--scope", help="Repeatable glob this note applies to"),
    confidence: float = typer.Option(0.6, "--confidence", min=0.0, max=1.0),
    evidence: list[str] = typer.Option([], "--evidence", help="Repeatable evidence reference"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Hand-author a durable context file."""
    try:
        item = write_context_file(
            _root(path),
            name,
            body,
            kind=kind,
            scope=list(scope),
            confidence=confidence,
            evidence=list(evidence),
        )
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    _emit({"name": item.name, "path": str(item.path), "kind": item.kind}, as_json=True)


@context_app.command("show")
def context_show(
    ctx: typer.Context,
    goal: str | None = typer.Option(
        None, "--goal", help="Rank context as it would be for this goal"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Print the context block exactly as a prompt would receive it."""
    root = _root(path)
    files = load_context_files(root)
    selected = select_context_files(files, goal=goal or "")
    block = compose_context_block(selected, limit=5)
    index = ContextLedger(root).render_index()
    console.print(
        block or "[dim](no durable context files)[/dim]", highlight=False, markup=not block
    )
    if index:
        console.print("\n## Stored context variables\n", highlight=False)
        console.print(index, highlight=False, markup=False)


@context_app.command("learn")
def context_learn(
    ctx: typer.Context,
    run_id: str | None = typer.Argument(None, help="Run to learn from (default: latest)"),
    apply: bool = typer.Option(False, "--apply", help="Apply the proposals"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Propose small, evidence-backed context edits from a verified run.

    Unverified runs yield nothing — a self-reported success is not evidence.
    """
    root = _root(path)
    engine = LoopEngine.from_root(root)
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    if run is None:
        err_console.print("[red]No run found to learn from.[/red]")
        raise typer.Exit(2)
    edits = propose_edits(root, run=run)
    payload = {"run_id": run.run_id, "proposals": [e.to_dict() for e in edits]}
    if not edits:
        payload["reason"] = "no verified evidence in this run"
        _emit(payload, as_json=True)
        return
    if not apply:
        _emit(payload, as_json=True)
        console.print("[dim]Re-run with --apply to write these into .loop/context/.[/dim]")
        return
    non_interactive = bool(ctx.obj and ctx.obj.get("non_interactive"))
    if not yes and not non_interactive:
        for edit in edits:
            console.print(f"[cyan]{edit.target}[/cyan] ← {edit.line}\n  [dim]{edit.evidence}[/dim]")
        if not typer.confirm("Apply these context edits?", default=False):
            raise typer.Exit(0)
    payload["applied"] = apply_edits(root, edits)
    _emit(payload, as_json=True)


@context_app.command("journal")
def context_journal(
    ctx: typer.Context,
    limit: int = typer.Option(20, "--limit"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show the append-only provenance log for context edits."""
    _emit(read_journal(_root(path), limit=limit), as_json=True)


@context_app.command("revert")
def context_revert(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Undo the most recent learned context edit."""
    record = revert_last(_root(path))
    if record is None:
        err_console.print("[yellow]Nothing to revert.[/yellow]")
        raise typer.Exit(1)
    _emit({"reverted": record}, as_json=True)


@app.command("tools")
def tools_cmd(ctx: typer.Context) -> None:
    reg = get_registry()
    _emit([t.model_dump() for t in reg.list()], as_json=True)


@app.command("history")
def history_cmd(ctx: typer.Context, path: Path | None = typer.Option(None, "--path")) -> None:
    engine = LoopEngine.from_root(_root(path))
    runs = engine.store.list_runs(50)
    _emit(
        [{"run_id": r.run_id, "status": r.status.value, "goal": r.goal[:100]} for r in runs],
        as_json=True,
    )


@app.command("clean")
def clean_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    yes: bool = typer.Option(False, "--yes"),
    force: bool = typer.Option(
        False,
        "--force",
        help="Also remove worktrees with uncommitted changes. DESTROYS unmerged work. Use with extreme care.",
    ),
) -> None:
    """Safely remove stale worktrees and evidence caches.

    Never deletes a worktree belonging to a still-active run (running,
    paused, waiting for host/approval), and never deletes a worktree with
    uncommitted changes unless --force is explicitly passed. Anything not
    safely removable is reported, not silently destroyed.
    """
    from uloop.control.worktree import safe_clean_worktrees

    root = _root(path)
    if not yes and not ctx.obj["non_interactive"]:
        console.print("Pass --yes to remove stale worktrees/evidence caches")
        raise typer.Exit(2)

    worktrees_dir = root / ".loop" / "worktrees"
    engine = LoopEngine.from_root(root)
    active_statuses = {
        FinalStatus.RUNNING,
        FinalStatus.PAUSED,
        FinalStatus.APPROVAL_REQUIRED,
        FinalStatus.WAITING_FOR_HOST,
    }
    active_run_ids = {
        run.run_id for run in engine.store.list_runs(1000) if run.status in active_statuses
    }

    removed, kept = safe_clean_worktrees(root, worktrees_dir, active_run_ids=active_run_ids)

    if force and kept:
        for status in list(kept):
            if status.associated_run_status == "active":
                continue  # never force-remove a live run's worktree
            if status.is_registered_git_worktree:
                from uloop.control.worktree import remove_worktree

                remove_worktree(root, status.path)
            elif status.path.exists():
                shutil.rmtree(status.path, ignore_errors=True)
            removed.append(status)
        kept = [s for s in kept if s.associated_run_status == "active"]

    evidence_dir = root / ".loop" / "evidence"
    if evidence_dir.exists():
        shutil.rmtree(evidence_dir, ignore_errors=True)

    if removed:
        console.print(
            f"Removed {len(removed)} stale worktree(s): {', '.join(s.run_id for s in removed)}"
        )
    if kept:
        console.print(
            f"\n[yellow]Kept {len(kept)} worktree(s) that were NOT safe to remove:[/yellow]"
        )
        for status in kept:
            console.print(f"  - {status.run_id}: {status.reason}")
            if status.dirty_summary:
                console.print(f"      [dim]{status.dirty_summary.splitlines()[0]}[/dim]")
        console.print(
            "\n[dim]These have uncommitted changes or belong to an active run. "
            "Review them manually, or pass --force to delete non-active ones anyway "
            "(this destroys unmerged work).[/dim]"
        )
    console.print("Cleaned evidence cache" + (" and stale worktrees" if removed else ""))


@app.command("export")
def export_cmd(
    ctx: typer.Context,
    run_id_arg: str | None = typer.Argument(None, metavar="RUN_ID"),
    output: Path | None = typer.Option(
        None, "--output", help="Write a safe, portable run package ZIP here."
    ),
    host: str | None = typer.Option(
        None, "--host", help="Legacy: --host krater for the Krater handoff package."
    ),
    run_id: str | None = typer.Option(None, "--run-id"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    root = _root(path)
    engine = LoopEngine.from_root(root)
    if output is not None:
        from uloop.portability.run_package import export_run

        rid = run_id_arg or run_id
        run = engine.store.get_run(rid) if rid else (engine.store.list_runs(1) or [None])[0]
        if not run:
            err_console.print("No run found to export")
            raise typer.Exit(2)
        report = export_run(root, run, output)
        _emit(
            {
                "package": str(report.output_path),
                "run_id": run.run_id,
                "file_count": report.file_count,
                "total_size": report.total_size,
                "secret_scan_matches": report.secret_scan_matches,
                "excluded_by_filename": report.excluded_by_filename,
            },
            as_json=True,
        )
        return
    if host != "krater":
        err_console.print(
            "Pass --output run.zip for a portable run export, or --host krater for the legacy handoff package"
        )
        raise typer.Exit(2)
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    if not run:
        raise typer.Exit(2)
    pkg = export_krater_package(root, run)
    _emit({"package": str(pkg)}, as_json=ctx.obj["json"] or True)


@app.command("import")
def import_cmd(
    ctx: typer.Context,
    archive: Path | None = typer.Argument(None, metavar="ARCHIVE"),
    on_conflict: str = typer.Option("reject", "--on-conflict", help="reject | rename | replace"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate only; make no changes."),
    approve_replace: bool = typer.Option(False, "--approve-replace"),
    host: str | None = typer.Option(
        None, "--host", help="Legacy: --host krater for the Krater result import."
    ),
    result: Path | None = typer.Option(None, "--result"),
    run_id: str | None = typer.Option(None, "--run-id"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    root = _root(path)
    if archive is not None and host is None:
        from uloop.portability.run_package import import_run

        if on_conflict not in ("reject", "rename", "replace"):
            err_console.print("--on-conflict must be one of: reject, rename, replace")
            raise typer.Exit(2)
        res = import_run(
            root,
            archive,
            on_conflict=on_conflict,  # type: ignore[arg-type]
            dry_run=dry_run,
            approve_replace=approve_replace,
        )
        _emit(
            {
                "ok": res.ok,
                "dry_run": res.dry_run,
                "imported": res.imported,
                "run_id": res.run_id,
                "final_run_id": res.final_run_id,
                "conflict_policy": res.conflict_policy,
                "rejected_reason": res.rejected_reason,
                "package_type": res.inspect.package_type,
                "schema_version": res.inspect.schema_version,
                "file_count": res.inspect.file_count,
                "total_size": res.inspect.total_size,
                "integrity_ok": res.inspect.integrity_ok,
                "secret_scan_matches": res.inspect.secret_scan_matches,
                "conflict_status": res.inspect.conflict_status,
                "planned_destination": res.inspect.planned_destination,
                "requires_approval": res.inspect.requires_approval,
            },
            as_json=True,
        )
        if not res.ok:
            raise typer.Exit(2)
        return
    if host != "krater":
        err_console.print(
            "Pass a run package ZIP, or --host krater --result <path> for the legacy import"
        )
        raise typer.Exit(2)
    engine = LoopEngine.from_root(root)
    run = engine.store.get_run(run_id) if run_id else (engine.store.list_runs(1) or [None])[0]
    if not run:
        raise typer.Exit(2)
    data = import_krater_result(root, run.run_id, result)
    _emit(
        {"imported": True, "data_keys": list(data.keys()) if isinstance(data, dict) else []},
        as_json=True,
    )


@app.command("import-inspect")
def import_inspect_cmd(
    archive: Path = typer.Argument(..., metavar="ARCHIVE"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Inspect a run package ZIP without importing it.

    Note: the review spec asked for `loop import inspect <zip>` as a nested
    subcommand. Typer/Click's argument parser does not reliably distinguish
    a group callback's positional argument from subcommand dispatch when
    both are present (confirmed by hitting real parse errors while wiring
    this up), so this is a flat command instead:
    `loop import-inspect <zip>`. `loop import <zip> --dry-run` covers the
    same "validate without importing" need via the primary command.
    """
    from uloop.portability.run_package import inspect_package

    root = _root(path)
    result = inspect_package(archive, root=root)
    _emit(
        {
            "ok": result.ok,
            "package_type": result.package_type,
            "schema_version": result.schema_version,
            "run_id": result.run_id,
            "file_count": result.file_count,
            "total_size": result.total_size,
            "integrity_ok": result.integrity_ok,
            "secret_scan_matches": result.secret_scan_matches,
            "conflict_status": result.conflict_status,
            "planned_destination": result.planned_destination,
            "requires_approval": result.requires_approval,
            "rejected_reason": result.rejected_reason,
        },
        as_json=True,
    )
    if not result.ok:
        raise typer.Exit(2)


# ---- design subcommands ----


@design_app.command("sync")
def design_sync(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    network: bool = typer.Option(False, "--network"),
) -> None:
    from uloop.design.catalog import sync_catalog

    root = _root(path)
    cfg = load_config(root)
    result = sync_catalog(
        root, allow_network=network and cfg.trusted_sources.allow_network or network
    )
    _emit(result, as_json=True)


@design_app.command("classify")
def design_classify(
    goal: str = typer.Option(..., "--goal"), path: Path | None = typer.Option(None, "--path")
) -> None:
    from uloop.design.classifier import classify_product

    _emit(classify_product(goal), as_json=True)


@design_app.command("select")
def design_select(
    goal: str = typer.Option(..., "--goal"), path: Path | None = typer.Option(None, "--path")
) -> None:
    from uloop.design.classifier import classify_product
    from uloop.design.scorer import score_references

    root = _root(path)
    profile = classify_product(goal)
    scores = [s.model_dump() for s in score_references(root, profile)]
    _emit({"profile": profile, "selected": scores}, as_json=True)


@design_app.command("compile")
def design_compile(
    goal: str = typer.Option(..., "--goal"), path: Path | None = typer.Option(None, "--path")
) -> None:
    from uloop.design.compiler import compile_design_system

    _emit(compile_design_system(_root(path), goal), as_json=True)


@design_app.command("audit")
def design_audit_cmd(path: Path | None = typer.Option(None, "--path")) -> None:
    from uloop.design.audit import audit_design

    _emit(audit_design(_root(path)), as_json=True)


@design_app.command("inspect")
def design_inspect(path: Path | None = typer.Option(None, "--path")) -> None:
    root = _root(path)
    di = root / ".design-intelligence"
    files = [p.name for p in di.glob("*")] if di.exists() else []
    _emit(
        {"dir": str(di), "files": files, "design_md": (root / "DESIGN.md").exists()}, as_json=True
    )


@patterns_app.command("list")
def patterns_list() -> None:
    root = _pkg_root() / ".loop-defaults" / "patterns"
    names = [p.name for p in root.iterdir() if p.is_dir()] if root.exists() else []
    _emit(names, as_json=True)


@patterns_app.command("inspect")
def patterns_inspect(name: str = typer.Argument(...)) -> None:
    root = _pkg_root() / ".loop-defaults" / "patterns" / name
    if not root.exists():
        raise typer.Exit(2)
    data = {f.name: f.read_text(encoding="utf-8")[:2000] for f in root.iterdir() if f.is_file()}
    _emit(data, as_json=True)


if __name__ == "__main__":
    app()


@team_app.command("list")
def team_list_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """List specialized, project-editable agent roles."""
    registry = load_agent_registry(_root(path))
    payload = [
        {
            "name": agent.name,
            "purpose": agent.purpose,
            "maximum_iterations": agent.maximum_iterations,
            "source": str(agent.source_path) if agent.source_path else None,
        }
        for agent in registry.list()
    ]
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    table = Table("Agent", "Purpose", "Max iterations")
    for agent in payload:
        table.add_row(agent["name"], agent["purpose"], str(agent["maximum_iterations"]))
    console.print(table)


@team_app.command("inspect")
def team_inspect_cmd(
    ctx: typer.Context,
    name: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show one agent's prompt, permissions, evidence, and handoffs."""
    agent = load_agent_registry(_root(path)).get(name)
    _emit(agent.model_dump(mode="json"), as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])


def _job_store(root: Path) -> JobStore:
    cfg = load_config(root)
    return JobStore(root / cfg.orchestration.jobs_db)


@app.command("do")
def do_cmd(
    ctx: typer.Context,
    goal: str = typer.Argument(..., help="Project idea — any text, e.g. 'attendance website' or 'e-commerce for shoes'"),
    files: list[Path] | None = typer.Option(None, "--files", help="Files to upload (images, pdf, docx, ppt, xlsx, mp4, md — any). Repeatable or glob: --files ./mockup.png --files ./spec.pdf"),
    file_glob: str | None = typer.Option(None, "--file-glob", help="Glob for bulk upload, e.g. './mockups/*'"),
    host: str = typer.Option("auto", "--host", help="Host: auto|jcode|claude_code|codex|gemini|agent_zero|..."),
    parallel: int = typer.Option(4, "--parallel", min=1, max=8, help="Max parallel makers (4 is your 4+4)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan and upload only, don't execute"),
    pages: str = typer.Option("", "--pages", help="Comma-separated pages (optional, auto-derived if empty)"),
    features: str = typer.Option("", "--features", help="Comma-separated features"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Easiest way — one command like jcode: handles files, universal 4+4, and execution.

    Example:
      loop do "daily attendance website" --files ./mockup.png --files ./spec.pdf --host jcode
      loop do "e-commerce for shoes" --file-glob "./assets/*" --parallel 4
    """
    import glob as globmod

    root = _root(path)
    if not (root / ".loop" / "config.yaml").exists():
        init_cmd(ctx, path)
    # Bulk + individual file upload — any type we verified (png/jpg/pdf/docx/ppt/xlsx/mp4/md/txt/csv)
    ledger = ContextLedger(root)
    uploaded: list[str] = []
    all_paths: list[Path] = list(files or [])
    if file_glob:
        # glob may be relative to root or CWD
        for pat in [file_glob]:
            for match in globmod.glob(str(root / pat) if not Path(pat).is_absolute() else pat):
                all_paths.append(Path(match))
            # also try as-is (for shell-expanded globs)
            if not all_paths:
                for match in globmod.glob(pat):
                    all_paths.append(Path(match))
    for f in all_paths:
        p = Path(f)
        if not p.exists():
            # try relative to root
            p = root / f
        if not p.is_file():
            err_console.print(f"[yellow]skip missing file: {f}[/yellow]")
            continue
        try:
            var = ledger.capture_file(p)
            uploaded.append(f"{var.handle} [{var.kind}]")
        except Exception as exc:
            err_console.print(f"[yellow]skip {f}: {exc}[/yellow]")

    brief = ProjectBrief(
        goal=goal,
        business_name=None,
        industry=None,
        services=[],
        location=None,
        reference_urls=[],
        visual_direction=None,
        target_audience=None,
        required_pages=[item.strip() for item in pages.split(",") if item.strip()],
        features=[item.strip() for item in features.split(",") if item.strip()],
        host_preference=host,
    )
    # Universal 4+4 maker-checker for any idea (not attendance-only)
    graph = LoopBrain(load_agent_registry(root)).build_maker_checker_graph(brief)
    _job_store(root).save_graph(graph)
    if ctx.obj["json"]:
        payload = {"graph": graph.model_dump(mode="json"), "uploaded": uploaded, "parallel": parallel}
        _emit(payload, as_json=True)
        return
    if uploaded:
        console.print(f"[green]Uploaded {len(uploaded)} files:[/green] " + ", ".join(uploaded))
        console.print(f"[dim]{ledger.render_index(limit=8)}[/dim]")
    console.print(f"[bold]Graph:[/bold] {graph.graph_id}  [bold]jobs:[/bold] {len(graph.jobs)} (8 makers + 8 checkers)  [bold]host:[/bold] {host}  [bold]parallel:[/bold] {parallel}")
    table = Table("Job", "Agent", "Kind", "Title")
    for job in graph.jobs:
        table.add_row(job.job_id[:12], job.assigned_agent, job.job_kind, job.title[:40])
    console.print(table)
    if dry_run:
        console.print("[yellow]Dry run — not executing. Run `loop jobs run-parallel --graph <id> --max-parallel 4` to execute.[/yellow]")
        return
    # Execute via existing parallel dispatcher — same 4+4 overlapping lane verified offline
    # Map --host auto -> None so dispatcher auto-detects (jcode fastest when present)
    host_arg = None if host == "auto" else host
    try:
        results = JobDispatcher(root, _job_store(root)).run_graph_parallel(graph.graph_id, host=host_arg, max_parallel=parallel)
    except Exception as exc:
        err_console.print(f"[red]execution failed: {exc}[/red]")
        raise typer.Exit(1)
    if not results:
        console.print("No jobs executed (check `loop jobs list`).")
        return
    run_table = Table("Job", "Status", "Run", "Reason")
    for result in results:
        run_table.add_row(result.job_id[:12], result.status.value, result.run_id or "-", (result.reason or "-")[:60])
    console.print(run_table)
    console.print(f"\n[green]Done.[/green] Graph {graph.graph_id} — `loop jobs list --graph {graph.graph_id}` for details, `loop report` for evidence.")

@app.command("orchestrate")
def orchestrate_cmd(
    ctx: typer.Context,
    goal: str = typer.Option(..., "--goal"),
    business_name: str | None = typer.Option(None, "--business-name"),
    industry: str | None = typer.Option(None, "--industry"),
    services: str = typer.Option("", "--services", help="Comma-separated services"),
    location: str | None = typer.Option(None, "--location"),
    reference: list[str] | None = typer.Option(None, "--reference"),
    visual_direction: str | None = typer.Option(None, "--visual-direction"),
    target_audience: str | None = typer.Option(None, "--target-audience"),
    pages: str = typer.Option("", "--pages", help="Comma-separated pages"),
    features: str = typer.Option("", "--features", help="Comma-separated features"),
    host: str = typer.Option("auto", "--host"),
    execute: bool = typer.Option(
        False, "--execute", help="Immediately execute ready jobs after planning."
    ),
    max_jobs: int | None = typer.Option(None, "--max-jobs", min=1),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Ask discovery questions or create a durable multi-agent task graph."""
    root = _root(path)
    if not (root / ".loop" / "config.yaml").exists():
        init_cmd(ctx, path)
    brief = ProjectBrief(
        goal=goal,
        business_name=business_name,
        industry=industry,
        services=[item.strip() for item in services.split(",") if item.strip()],
        location=location,
        reference_urls=list(reference or []),
        visual_direction=visual_direction,
        target_audience=target_audience,
        required_pages=[item.strip() for item in pages.split(",") if item.strip()],
        features=[item.strip() for item in features.split(",") if item.strip()],
        host_preference=host,
    )
    graph = LoopBrain(load_agent_registry(root)).build_graph(brief)
    _job_store(root).save_graph(graph)
    payload = graph.model_dump(mode="json")
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    console.print(f"[bold]Graph:[/bold] {graph.graph_id}  [bold]status:[/bold] {graph.status}")
    if graph.questions:
        console.print("[yellow]Answer these questions before jobs are dispatched:[/yellow]")
        for index, question in enumerate(graph.questions, 1):
            console.print(f"  {index}. {question.question}")
        console.print("Rerun `loop orchestrate` with the missing fields supplied.")
        return
    table = Table("Job", "Agent", "Task", "Dependencies")
    for job in graph.jobs:
        table.add_row(job.job_id, job.assigned_agent, job.title, ", ".join(job.dependencies) or "-")
    console.print(table)

    if execute:
        console.print("\n[bold]Executing ready jobs[/bold] (sequential)")
        results = JobDispatcher(root, _job_store(root)).run_graph(
            graph.graph_id, host=None if host == "auto" else host, max_jobs=max_jobs
        )
        if not results:
            console.print("No dependency-ready jobs to execute.")
            return
        run_table = Table("Job", "Status", "Run", "Reason")
        for result in results:
            run_table.add_row(
                result.job_id, result.status.value, result.run_id or "-", result.reason or "-"
            )
        console.print(run_table)


@app.command("graph")
def graph_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Inspect a persisted task graph."""
    graph = _job_store(_root(path)).get_graph(graph_id)
    if not graph:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    _emit(graph.model_dump(mode="json"), as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])


@jobs_app.command("list")
def jobs_list_cmd(
    ctx: typer.Context,
    graph_id: str | None = typer.Option(None, "--graph"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """List durable jobs, optionally for one graph."""
    jobs = _job_store(_root(path)).list_jobs(graph_id)
    payload = [job.model_dump(mode="json") for job in jobs]
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    table = Table("Job", "Graph", "Status", "Agent", "Title")
    for job in jobs:
        table.add_row(job.job_id, job.graph_id, job.status.value, job.assigned_agent, job.title)
    console.print(table)


@jobs_app.command("inspect")
def jobs_inspect_cmd(
    ctx: typer.Context,
    job_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    job = _job_store(_root(path)).get_job(job_id)
    if not job:
        raise typer.BadParameter(f"unknown job: {job_id}")
    _emit(job.model_dump(mode="json"), as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])


@jobs_app.command("cancel")
def jobs_cancel_cmd(
    ctx: typer.Context,
    job_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    job = _job_store(_root(path)).set_job_status(job_id, JobStatus.CANCELLED)
    _emit(job.model_dump(mode="json"), as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])


@jobs_app.command("retry")
def jobs_retry_cmd(
    ctx: typer.Context,
    job_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    store = _job_store(_root(path))
    current = store.get_job(job_id)
    if not current:
        raise typer.BadParameter(f"unknown job: {job_id}")
    if current.status not in {JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.BLOCKED}:
        raise typer.BadParameter("only failed, cancelled, or blocked jobs can be retried")
    job = store.set_job_status(job_id, JobStatus.PLANNED, failure_reason=None)
    _emit(job.model_dump(mode="json"), as_json=ctx.obj["json"], quiet=ctx.obj["quiet"])


@jobs_app.command("ready")
def jobs_ready_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    limit: int = typer.Option(3, "--limit", min=1, max=20),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Preview dependency-ready, non-overlapping jobs without executing them."""
    store = _job_store(_root(path))
    graph = store.get_graph(graph_id)
    if not graph:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    ready = DependencyScheduler().ready_jobs(graph, limit=limit)
    store.save_graph(graph)
    _emit(
        [job.model_dump(mode="json") for job in ready],
        as_json=ctx.obj["json"],
        quiet=ctx.obj["quiet"],
    )


@jobs_app.command("run")
def jobs_run_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    host: str | None = typer.Option(None, "--host"),
    max_jobs: int | None = typer.Option(None, "--max-jobs", min=1),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Execute dependency-ready jobs sequentially through the loop engine.

    Sequential by design: parallel execution requires worktree-per-job and
    merge-conflict handling, which are not implemented yet.
    """
    root = _root(path)
    store = _job_store(root)
    if store.get_graph(graph_id) is None:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    dispatcher = JobDispatcher(root, store)
    results = dispatcher.run_graph(graph_id, host=host, max_jobs=max_jobs)
    payload = [result.to_dict() for result in results]
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    if not results:
        console.print("No dependency-ready jobs to execute.")
        return
    table = Table("Job", "Status", "Run", "Reason")
    for result in results:
        table.add_row(
            result.job_id, result.status.value, result.run_id or "-", result.reason or "-"
        )
    console.print(table)


@jobs_app.command("sync")
def jobs_sync_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Re-check jobs waiting on an external host and update them from the
    underlying run's real outcome, unblocking dependents."""
    root = _root(path)
    store = _job_store(root)
    if store.get_graph(graph_id) is None:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    results = JobDispatcher(root, store).reconcile_graph(graph_id)
    payload = [result.to_dict() for result in results]
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    if not results:
        console.print("No jobs were waiting on a host.")
        return
    table = Table("Job", "Status", "Run", "Reason")
    for result in results:
        table.add_row(
            result.job_id, result.status.value, result.run_id or "-", result.reason or "-"
        )
    console.print(table)


@jobs_app.command("run-parallel")
def jobs_run_parallel_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    host: str | None = typer.Option(None, "--host"),
    max_parallel: int = typer.Option(3, "--max-parallel", min=1, help="Max concurrent jobs"),
    max_rounds: int | None = typer.Option(None, "--max-rounds", min=1),
    base_branch: str | None = typer.Option(
        None, "--base-branch", help="Defaults to the repo's current branch"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Execute dependency-ready, non-conflicting jobs concurrently, with
    merge-back into the base branch after each completion.

    Each job runs in its own git worktree (inherited from LoopEngine).
    A job only reaches 'completed' after a successful merge; a real merge
    conflict downgrades it to 'failed' with merge_status=conflict so
    dependents never build on unintegrated work.

    Known limitation: cancelling mid-run (see `loop jobs cancel`) does not
    interrupt a job already executing in a worker thread.
    """
    root = _root(path)
    store = _job_store(root)
    if store.get_graph(graph_id) is None:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    results = JobDispatcher(root, store).run_graph_parallel(
        graph_id,
        host=host,
        max_parallel=max_parallel,
        max_rounds=max_rounds,
        base_branch=base_branch,
    )
    payload = [result.to_dict() for result in results]
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
        return
    if not results:
        console.print("No dependency-ready jobs to execute.")
        return
    table = Table("Job", "Status", "Run", "Merge/Reason")
    for result in results:
        table.add_row(
            result.job_id, result.status.value, result.run_id or "-", result.reason or "-"
        )
    console.print(table)
    failed_merges = [
        r for r in results if r.status.value == "failed" and "conflict" in (r.reason or "").lower()
    ]
    if failed_merges:
        console.print(
            f"\n[red]{len(failed_merges)} job(s) failed to merge due to conflicts.[/red] "
            "Their work exists on their own branch but was not integrated; resolve manually."
        )


@jobs_app.command("cancel-graph")
def jobs_cancel_graph_cmd(
    ctx: typer.Context,
    graph_id: str = typer.Argument(...),
    reason: str = typer.Option("cancelled by user", "--reason"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Cancel every job in the graph not yet running.

    Jobs already executing are left to finish -- there is no hard
    interrupt of an in-flight host subprocess.
    """
    root = _root(path)
    store = _job_store(root)
    if store.get_graph(graph_id) is None:
        raise typer.BadParameter(f"unknown graph: {graph_id}")
    cancelled = JobDispatcher(root, store).cancel_graph(graph_id, reason=reason)
    if ctx.obj["json"]:
        _emit({"cancelled": cancelled}, as_json=True)
        return
    if not cancelled:
        console.print("No cancellable jobs (nothing planned/ready/waiting).")
        return
    console.print(f"Cancelled {len(cancelled)} job(s): {', '.join(cancelled)}")
    running = [j for j in store.list_jobs(graph_id) if j.status.value == "running"]
    if running:
        console.print(
            f"[yellow]{len(running)} job(s) still running were left to finish "
            "(no hard interrupt implemented).[/yellow]"
        )


def research_cmd(
    ctx: typer.Context,
    topic: str = typer.Argument(..., metavar="TOPIC"),
    question: list[str] | None = typer.Option(
        None, "--question", help="Repeatable specific question"
    ),
    subject_domain: str | None = typer.Option(
        None, "--subject-domain", help="Client's own domain (ranked primary)"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Run a source-grounded research pass and save a cited report."""
    from uloop.research import (
        ProviderUnavailableError,
        ResearchEngine,
        ResearchOptions,
        build_provider,
    )

    root = _root(path)
    cfg = load_config(root)
    local_dir = root / cfg.research.local_documents
    provider = build_provider(
        searxng_url=cfg.research.searxng_url,
        local_documents=local_dir if local_dir.is_dir() else None,
    )
    engine = ResearchEngine(provider)
    options = ResearchOptions(
        max_queries=cfg.research.max_queries,
        results_per_query=cfg.research.results_per_query,
        max_sources=cfg.research.max_sources,
        subject_domain=subject_domain,
    )
    try:
        report = engine.gather(topic, list(question or []), options=options)
    except ProviderUnavailableError as exc:
        err_console.print(f"[red]No research provider available:[/red] {exc}")
        err_console.print(
            "Configure `research.searxng_url` in .loop/config.yaml, or place documents in "
            f"{cfg.research.local_documents}/"
        )
        raise typer.Exit(2) from exc

    reports_dir = root / cfg.research.reports_dir
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{report.report_id}.json").write_text(
        report.model_dump_json(indent=2), encoding="utf-8"
    )

    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
        return
    console.print(
        f"[bold]Report:[/bold] {report.report_id}  [bold]provider:[/bold] {report.provider_used}"
    )
    console.print(f"Sources found: {len(report.sources)}")
    table = Table("Type", "Score", "Title", "URL")
    for source in report.sources[:20]:
        table.add_row(
            source.source_type.value,
            f"{source.authority_score:.2f}",
            (source.title or "-")[:40],
            source.normalized_url[:60],
        )
    console.print(table)
    if report.unanswered:
        console.print("\n[yellow]Unanswered questions:[/yellow]")
        for item in report.unanswered:
            console.print(f"  - {item}")
    console.print(
        "\n[dim]Sources are evidence, not verified facts. Claims must be assessed "
        "before any agent publishes them.[/dim]"
    )


@app.command("sources")
def sources_cmd(
    ctx: typer.Context,
    report_id: str = typer.Argument(..., metavar="REPORT_ID"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show the full source list and claim confidence for a research report."""
    from uloop.research import ResearchReport

    root = _root(path)
    cfg = load_config(root)
    report_path = root / cfg.research.reports_dir / f"{report_id}.json"
    if not report_path.is_file():
        raise typer.BadParameter(f"unknown research report: {report_id}")
    report = ResearchReport.model_validate_json(report_path.read_text(encoding="utf-8"))

    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
        return
    console.print(f"[bold]{report.topic}[/bold]  ({report.report_id})")
    table = Table("ID", "Type", "Score", "Published", "URL")
    for source in report.sources:
        table.add_row(
            source.source_id,
            source.source_type.value,
            f"{source.authority_score:.2f}",
            source.published_at or "-",
            source.normalized_url[:60],
        )
    console.print(table)
    if report.claims:
        console.print("\n[bold]Claims[/bold]")
        claims = Table("Confidence", "Statement", "Sources")
        for claim in report.claims:
            claims.add_row(claim.confidence.value, claim.statement[:60], str(len(claim.source_ids)))
        console.print(claims)
    if report.conflicts:
        console.print("\n[yellow]Conflicting claims recorded:[/yellow]")
        for conflict in report.conflicts:
            console.print(f"  - {conflict.question}: {' | '.join(conflict.positions)}")


seo_app = typer.Typer(help="Technical and on-page SEO auditing")
app.add_typer(seo_app, name="seo")


@seo_app.command("audit")
def seo_audit_cmd(
    ctx: typer.Context,
    site: Path = typer.Argument(..., metavar="BUILD_DIR", help="Directory of built HTML"),
    local_business: bool = typer.Option(
        False, "--local-business", help="Expect LocalBusiness structured data"
    ),
    fail_on_blocking: bool = typer.Option(
        False, "--fail-on-blocking", help="Exit non-zero if critical/high findings exist"
    ),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Audit built HTML for technical and on-page SEO defects.

    Audits what is verifiable from files on disk. Checks that genuinely
    need a live URL (Core Web Vitals, index status, redirect chains) are
    reported as SKIPPED with a reason -- never estimated.
    """
    from uloop.seo import SeoOptions, audit_site

    root = _root(path)
    report = audit_site(site, options=SeoOptions(expect_local_business=local_business))

    reports_dir = root / ".loop" / "seo"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{report.report_id}.json").write_text(
        report.model_dump_json(indent=2), encoding="utf-8"
    )

    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
    else:
        counts = report.counts_by_severity()
        console.print(f"[bold]SEO report:[/bold] {report.report_id}")
        console.print(f"Pages audited: {len(report.pages)}")
        console.print(
            "Findings: "
            f"[red]{counts['critical']} critical[/red], "
            f"[yellow]{counts['high']} high[/yellow], "
            f"{counts['medium']} medium, {counts['low']} low"
        )
        findings = report.all_findings()
        if findings:
            table = Table("Severity", "Check", "Location", "Issue", "Fix")
            for finding in findings[:40]:
                table.add_row(
                    finding.severity.value,
                    finding.check,
                    finding.location[:24],
                    finding.message[:52],
                    finding.remediation[:52],
                )
            console.print(table)
        skipped = report.skipped_checks()
        if skipped:
            console.print("\n[dim]Not checked (requires a live URL):[/dim]")
            for check in skipped:
                console.print(f"  [dim]- {check.name}: {check.skipped_reason}[/dim]")

    if fail_on_blocking and report.blocking_findings():
        raise typer.Exit(1)


@seo_app.command("report")
def seo_report_cmd(
    ctx: typer.Context,
    report_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show a saved SEO report."""
    from uloop.seo import SeoReport

    root = _root(path)
    report_path = root / ".loop" / "seo" / f"{report_id}.json"
    if not report_path.is_file():
        raise typer.BadParameter(f"unknown SEO report: {report_id}")
    report = SeoReport.model_validate_json(report_path.read_text(encoding="utf-8"))
    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
        return
    console.print(f"[bold]{report.report_id}[/bold]  root={report.root}")
    console.print(f"Pages: {len(report.pages)}  counts: {report.counts_by_severity()}")
    table = Table("Severity", "Check", "Location", "Issue")
    for finding in report.all_findings():
        table.add_row(
            finding.severity.value, finding.check, finding.location[:26], finding.message[:60]
        )
    console.print(table)


aeo_app = typer.Typer(help="Answer-engine optimization (AEO) auditing")
app.add_typer(aeo_app, name="aeo")


@aeo_app.command("audit")
def aeo_audit_cmd(
    ctx: typer.Context,
    site: Path = typer.Argument(..., metavar="BUILD_DIR"),
    subject_name: str | None = typer.Option(None, "--subject-name", help="Business/entity name"),
    require_provenance: bool = typer.Option(False, "--require-provenance"),
    fail_on_blocking: bool = typer.Option(False, "--fail-on-blocking"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Audit built HTML for answer-engine readiness.

    Checks question coverage, direct/self-contained answers, FAQ schema
    parity with visible content, entity clarity, and provenance signals.
    Provenance is a presence check only -- it cannot verify that a stated
    author or date is truthful.
    """
    from uloop.aeo import AeoOptions, audit_aeo

    root = _root(path)
    report = audit_aeo(
        site,
        options=AeoOptions(subject_name=subject_name, require_provenance=require_provenance),
    )
    reports_dir = root / ".loop" / "aeo"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{report.report_id}.json").write_text(
        report.model_dump_json(indent=2), encoding="utf-8"
    )

    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
    else:
        counts = report.counts_by_severity()
        questions = sum(len(p.question_blocks) for p in report.pages)
        console.print(f"[bold]AEO report:[/bold] {report.report_id}")
        console.print(f"Pages: {len(report.pages)}   question blocks found: {questions}")
        console.print(
            "Findings: "
            f"[red]{counts['critical']} critical[/red], "
            f"[yellow]{counts['high']} high[/yellow], "
            f"{counts['medium']} medium, {counts['low']} low"
        )
        findings = report.all_findings()
        if findings:
            table = Table("Severity", "Check", "Location", "Issue", "Fix")
            for finding in findings[:40]:
                table.add_row(
                    finding.severity.value,
                    finding.check,
                    finding.location[:22],
                    finding.message[:50],
                    finding.remediation[:50],
                )
            console.print(table)
        skipped = report.skipped_checks()
        if skipped:
            console.print("\n[dim]Not checked:[/dim]")
            for check in skipped:
                console.print(f"  [dim]- {check.name}: {check.skipped_reason}[/dim]")

    if fail_on_blocking and report.blocking_findings():
        raise typer.Exit(1)


@aeo_app.command("report")
def aeo_report_cmd(
    ctx: typer.Context,
    report_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show a saved AEO report."""
    from uloop.aeo import AeoReport

    root = _root(path)
    report_path = root / ".loop" / "aeo" / f"{report_id}.json"
    if not report_path.is_file():
        raise typer.BadParameter(f"unknown AEO report: {report_id}")
    report = AeoReport.model_validate_json(report_path.read_text(encoding="utf-8"))
    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
        return
    console.print(f"[bold]{report.report_id}[/bold]  root={report.root}")
    console.print(f"counts: {report.counts_by_severity()}")
    table = Table("Severity", "Check", "Location", "Issue")
    for finding in report.all_findings():
        table.add_row(
            finding.severity.value, finding.check, finding.location[:24], finding.message[:60]
        )
    console.print(table)


security_app = typer.Typer(help="Security orchestration: scan, triage, SBOM")
app.add_typer(security_app, name="security")


@security_app.command("scan")
def security_scan_cmd(
    ctx: typer.Context,
    target: Path = typer.Argument(Path("."), metavar="TARGET"),
    fail_on_blocking: bool = typer.Option(False, "--fail-on-blocking"),
    no_sbom: bool = typer.Option(False, "--no-sbom"),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Run all installed scanners, normalize and deduplicate findings.

    Reports coverage explicitly: an empty result from zero installed
    scanners is never presented as a clean codebase.
    """
    from uloop.security import SecurityOrchestrator

    root = _root(path)
    report = SecurityOrchestrator().scan(target, include_sbom=not no_sbom)

    reports_dir = root / ".loop" / "security"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{report.report_id}.json").write_text(
        report.model_dump_json(indent=2), encoding="utf-8"
    )

    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
    else:
        counts = report.counts_by_severity()
        console.print(f"[bold]Security report:[/bold] {report.report_id}")
        console.print(
            "Open findings: "
            f"[red]{counts['critical']} critical[/red], "
            f"[yellow]{counts['high']} high[/yellow], "
            f"{counts['medium']} medium, {counts['low']} low"
        )
        scan_table = Table("Scanner", "Ran", "Parsed", "Note")
        for run in report.scanner_runs:
            scan_table.add_row(
                run.name,
                "yes" if run.ran else "no",
                str(run.findings_parsed),
                (run.error or run.skipped_reason or "-")[:52],
            )
        console.print(scan_table)
        findings = report.open_findings()
        if findings:
            table = Table("Severity", "Category", "Scanners", "Location", "Issue", "Fix")
            for finding in findings[:40]:
                table.add_row(
                    finding.severity.value,
                    finding.category.value,
                    ",".join(finding.scanners_reporting)[:16],
                    (finding.location or finding.package or "-")[:22],
                    finding.title[:40],
                    finding.remediation[:40],
                )
            console.print(table)
        if report.sbom:
            console.print(f"\nSBOM components: {len(report.sbom)}")
        console.print(f"\n[dim]{report.coverage_statement()}[/dim]")

    if fail_on_blocking and report.blocking_findings():
        raise typer.Exit(1)


@security_app.command("report")
def security_report_cmd(
    ctx: typer.Context,
    report_id: str = typer.Argument(...),
    path: Path | None = typer.Option(None, "--path"),
) -> None:
    """Show a saved security report."""
    from uloop.security import ScanReport

    root = _root(path)
    report_path = root / ".loop" / "security" / f"{report_id}.json"
    if not report_path.is_file():
        raise typer.BadParameter(f"unknown security report: {report_id}")
    report = ScanReport.model_validate_json(report_path.read_text(encoding="utf-8"))
    if ctx.obj["json"]:
        _emit(report.model_dump(mode="json"), as_json=True)
        return
    console.print(f"[bold]{report.report_id}[/bold]  root={report.root}")
    table = Table("Severity", "Category", "Scanners", "Location", "Issue")
    for finding in report.open_findings():
        table.add_row(
            finding.severity.value,
            finding.category.value,
            ",".join(finding.scanners_reporting)[:18],
            (finding.location or finding.package or "-")[:24],
            finding.title[:50],
        )
    console.print(table)
    console.print(f"\n[dim]{report.coverage_statement()}[/dim]")


@security_app.command("sbom")
def security_sbom_cmd(
    ctx: typer.Context,
    target: Path = typer.Argument(Path("."), metavar="TARGET"),
) -> None:
    """Generate a dependency inventory from manifests on disk.

    Manifest-based: reports declared dependencies. Not a resolved,
    transitive SBOM.
    """
    from uloop.security.normalizers import extract_sbom

    components = extract_sbom(target)
    if ctx.obj["json"]:
        _emit([c.model_dump(mode="json") for c in components], as_json=True)
        return
    if not components:
        console.print(
            "No dependency manifests found (requirements.txt, package.json, pyproject.toml)."
        )
        return
    table = Table("Ecosystem", "Name", "Version", "Source")
    for component in components:
        table.add_row(
            component.ecosystem, component.name, component.version or "-", component.source_file
        )
    console.print(table)
    console.print(
        f"\n{len(components)} declared components. "
        "[dim]Manifest-derived; transitive dependencies are not resolved.[/dim]"
    )


@app.command("integrations")
def integrations_cmd(ctx: typer.Context) -> None:
    """Show optional open-source accelerators without making them core dependencies."""
    items = [item.model_dump(mode="json") for item in integration_catalog()]
    if ctx.obj["json"]:
        _emit(items, as_json=True)
        return
    table = Table("Integration", "Category", "Status", "Purpose")
    for item in items:
        table.add_row(item["name"], item["category"], item["status"], item["purpose"])
    console.print(table)


discipline_app = typer.Typer(
    help="Engineering discipline: charter, declaration ledger, diff gates",
)
app.add_typer(discipline_app, name="discipline")


@discipline_app.command("charter")
def discipline_charter_cmd(ctx: typer.Context) -> None:
    """Print the discipline contract injected into every bounded-execution prompt."""
    from uloop.discipline.charter import (
        PRINCIPLES,
        render_charter,
        render_declaration_protocol,
    )

    if ctx.obj["json"]:
        _emit(
            [
                {
                    "key": p.key,
                    "title": p.title,
                    "rule": p.rule,
                    "checks": list(p.checks),
                    "gate": p.gate,
                }
                for p in PRINCIPLES
            ],
            as_json=True,
        )
        return
    console.print(render_charter())
    console.print()
    console.print(render_declaration_protocol())


dashboard_app = typer.Typer(
    help="Control-room bridge: check reachability and inspect wiring",
)
app.add_typer(dashboard_app, name="dashboard")


@dashboard_app.command("ping")
def dashboard_ping_cmd(
    ctx: typer.Context,
    url: str | None = typer.Option(
        None, "--url", help="Control-room base URL", envvar="ULOOP_DASHBOARD_URL"
    ),
    token: str | None = typer.Option(
        None, "--token", help="Bearer token", envvar="ULOOP_DASHBOARD_TOKEN"
    ),
) -> None:
    """Verify the control room is reachable before betting a run on it."""
    from uloop.control.bridge import DashboardBridge

    bridge = DashboardBridge.from_env(url, token)
    if bridge is None:
        _emit(
            {
                "configured": False,
                "hint": "pass --url or set ULOOP_DASHBOARD_URL",
            },
            as_json=ctx.obj["json"],
        )
        raise typer.Exit(2)
    ok, detail = bridge.ping()
    payload = {
        "configured": True,
        "url": bridge.base_url,
        "authenticated": bool(bridge.token),
        "reachable": ok,
        "detail": detail,
    }
    if ctx.obj["json"]:
        _emit(payload, as_json=True)
    else:
        console.print(
            f"{'[green]reachable[/green]' if ok else '[red]unreachable[/red]'} "
            f"{bridge.base_url} — {detail}"
        )
    raise typer.Exit(0 if ok else 1)


@discipline_app.command("check")
def discipline_check_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path", help="Project root (default: cwd)"),
    note: Path | None = typer.Option(
        None, "--note", help="File containing the host's declaration block"
    ),
    allow: list[str] = typer.Option(
        [], "--allow", help="Glob of files the task was allowed to touch (repeatable)"
    ),
    strict: bool = typer.Option(False, "--strict", help="Promote advisory warnings to failures"),
) -> None:
    """Score the working-tree diff against the four discipline gates."""
    from uloop.discipline import gates as discipline_gates
    from uloop.discipline.ledger import parse_declarations, read_session_declarations
    from uloop.verify.git_evidence import collect_unified_diff

    root = (path or Path.cwd()).resolve()
    declarations = (
        parse_declarations(note.read_text(encoding="utf-8", errors="replace"))
        if note and note.exists()
        else read_session_declarations([root / ".loop" / "HOST_NOTE.md"])
    )
    report = discipline_gates.evaluate(
        run_id="working-tree",
        diff=collect_unified_diff(root),
        allowed_files=list(allow),
        declarations=declarations,
        strict=strict,
    )
    if ctx.obj["json"]:
        _emit(report.to_dict(), as_json=True)
    else:
        console.print(report.render_markdown())
    if report.failures:
        raise typer.Exit(1)


@discipline_app.command("journal")
def discipline_journal_cmd(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Show the declaration ledger — what agents assumed, run by run."""
    from uloop.discipline.ledger import read_journal

    rows = read_journal((path or Path.cwd()).resolve(), limit=limit)
    if ctx.obj["json"]:
        _emit(rows, as_json=True)
        return
    if not rows:
        console.print("[dim]No declarations recorded yet.[/dim]")
        return
    table = Table("Run", "Assumptions", "Ambiguities", "Tradeoffs", "Out of scope")
    for row in rows:
        table.add_row(
            str(row.get("run_id", "-")),
            str(len(row.get("assumptions") or [])),
            str(len(row.get("ambiguities") or [])),
            str(len(row.get("tradeoffs") or [])),
            str(len(row.get("out_of_scope") or [])),
        )
    console.print(table)


# ---------------------------------------------------------------------------
# Knowledge Graph plane
#
# `graphify` distributes its graph as one markdown skill per assistant, which
# means only the assistants somebody wrote a file for can use it. These commands
# plus the prompt injection in uloop.graph.render make the same graph available
# to every host in the registry, including hosts with no skill mechanism.
# ---------------------------------------------------------------------------


def _load_graph_or_exit(root: Path, explicit: Path | None):
    from uloop.graph import load_graph

    graph, source = load_graph(root, explicit=explicit)
    if graph is None:
        err_console.print(
            "[red]No project graph found.[/red] Build one with `loop graph build` "
            "(uses graphify when installed, otherwise a local, dependency-free pass)."
        )
        raise typer.Exit(code=2)
    return graph, source


@graph_app.command("build")
def graph_build(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    local: bool = typer.Option(
        False, "--local", help="Force the built-in extractor, skip graphify"
    ),
    max_files: int | None = typer.Option(
        None, "--max-files", help="Cap files scanned (local pass)"
    ),
) -> None:
    """Build (or rebuild) the project knowledge graph."""
    from uloop.graph import build_graph

    root = _root(path)
    graph, source = build_graph(root, prefer_graphify=not local, max_files=max_files)
    payload = {"built": True, **source.to_dict(), **graph.stats()}
    _emit(payload, as_json=ctx.obj.get("json", False), quiet=True)
    if not ctx.obj.get("json", False):
        console.print(
            f"[green]Graph built[/green] — {payload['nodes']} concepts, {payload['edges']} relations "
            f"via [bold]{source.generator}[/bold] ({source.precision}) → {source.path}"
        )


@graph_app.command("status")
def graph_status(
    ctx: typer.Context,
    path: Path | None = typer.Option(None, "--path"),
    graph_path: Path | None = typer.Option(None, "--graph", help="Explicit graph.json"),
) -> None:
    """Report which graph the loop would use, and how precise it is."""
    from uloop.graph import discover_graph, load_graph
    from uloop.graph.discover import graphify_available

    root = _root(path)
    source = discover_graph(root, explicit=graph_path)
    graph, _ = load_graph(root, explicit=graph_path)
    payload = {
        "available": graph is not None,
        "graphify_installed": graphify_available(),
        "source": source.to_dict() if source else None,
        "stats": graph.stats() if graph else None,
    }
    _emit(payload, as_json=ctx.obj.get("json", False), quiet=True)
    if ctx.obj.get("json", False):
        return
    if graph is None:
        console.print("[yellow]No graph yet.[/yellow] Run `loop graph build`.")
        return
    stats = graph.stats()
    console.print(
        f"[bold]{stats['nodes']}[/bold] concepts · [bold]{stats['edges']}[/bold] relations "
        f"({stats['extracted_edges']} EXTRACTED / {stats['inferred_edges']} INFERRED)\n"
        f"generator [bold]{graph.generator}[/bold] — {source.precision if source else 'unknown'}"
    )


@graph_app.command("query")
def graph_query(
    ctx: typer.Context,
    question: str = typer.Argument(..., help="Plain-language question about the project"),
    limit: int = typer.Option(12, "--limit"),
    path: Path | None = typer.Option(None, "--path"),
    graph_path: Path | None = typer.Option(None, "--graph"),
) -> None:
    """Return a scoped subgraph for a question — cheaper than grepping."""
    root = _root(path)
    graph, _ = _load_graph_or_exit(root, graph_path)
    hits = graph.query(question, limit=limit)
    payload = {
        "question": question,
        "results": [{**node.to_dict(), "score": round(score, 3)} for node, score in hits],
    }
    _emit(payload, as_json=ctx.obj.get("json", False), quiet=True)
    if ctx.obj.get("json", False):
        return
    if not hits:
        console.print(
            "[yellow]No matching concepts.[/yellow] The graph may be stale — try `loop graph build`."
        )
        return
    table = Table(title=f"Subgraph for: {question}")
    table.add_column("Concept")
    table.add_column("Kind")
    table.add_column("Where")
    table.add_column("Degree", justify="right")
    for node, _score in hits:
        table.add_row(node.label, node.kind, node.location, str(graph.degree(node.id)))
    console.print(table)


@graph_app.command("explain")
def graph_explain(
    ctx: typer.Context,
    concept: str = typer.Argument(...),
    limit: int = typer.Option(20, "--limit"),
    path: Path | None = typer.Option(None, "--path"),
    graph_path: Path | None = typer.Option(None, "--graph"),
) -> None:
    """Show one concept and every relation it carries, with provenance."""
    root = _root(path)
    graph, _ = _load_graph_or_exit(root, graph_path)
    answer = graph.explain(concept, limit=limit)
    if answer is None:
        err_console.print(f"[yellow]Not in the graph:[/yellow] {concept}")
        raise typer.Exit(code=1)
    _emit(answer, as_json=ctx.obj.get("json", False), quiet=True)
    if ctx.obj.get("json", False):
        return
    node = answer["node"]
    console.print(f"[bold]{node['label']}[/bold]  ({node['kind']}) — {node['file'] or '—'}")
    console.print(f"degree {answer['degree']}")
    for conn in answer["connections"]:
        arrow = "-->" if conn["direction"] == "->" else "<--"
        # markup=False: relation/provenance tags are square-bracketed, and rich
        # would swallow them as style markup.
        console.print(
            f"  {arrow} {conn['node']} [{conn['relation']}] [{conn['confidence']}]", markup=False
        )
    if answer["truncated"]:
        console.print(f"  … {answer['truncated']} more (raise --limit)")


@graph_app.command("path")
def graph_path_cmd(
    ctx: typer.Context,
    source: str = typer.Argument(...),
    target: str = typer.Argument(...),
    max_hops: int = typer.Option(6, "--max-hops"),
    path: Path | None = typer.Option(None, "--path"),
    graph_path: Path | None = typer.Option(None, "--graph"),
) -> None:
    """Trace how two concepts connect."""
    root = _root(path)
    graph, _ = _load_graph_or_exit(root, graph_path)
    hops = graph.path(source, target, max_hops=max_hops)
    if hops is None:
        _emit(
            {"connected": False, "source": source, "target": target},
            as_json=ctx.obj.get("json", False),
            quiet=True,
        )
        if not ctx.obj.get("json", False):
            console.print(
                f"[yellow]No path[/yellow] between {source} and {target} within {max_hops} hops."
            )
        raise typer.Exit(code=1)
    _emit(
        {"connected": True, "hops": [h.render() for h in hops]},
        as_json=ctx.obj.get("json", False),
        quiet=True,
    )
    if not ctx.obj.get("json", False):
        console.print(f"[green]Path ({len(hops)} hops)[/green]")
        for hop in hops:
            console.print(f"  {hop.render()}", markup=False)


@graph_app.command("brief")
def graph_brief(
    ctx: typer.Context,
    focus: str = typer.Option("", "--focus", help="Bounded task text to scope the briefing"),
    max_tokens: int = typer.Option(1_400, "--max-tokens"),
    path: Path | None = typer.Option(None, "--path"),
    graph_path: Path | None = typer.Option(None, "--graph"),
) -> None:
    """Print the exact graph section that gets injected into every host prompt."""
    from uloop.graph import render_briefing

    root = _root(path)
    graph, source = _load_graph_or_exit(root, graph_path)
    briefing = render_briefing(
        graph,
        focus=focus,
        precision=source.precision if source else "unknown",
        max_tokens=max_tokens,
    )
    if ctx.obj.get("json", False):
        _emit({**briefing.to_dict(), "section": briefing.section}, as_json=True)
        return
    console.print(briefing.section)


@graph_app.command("skill")
def graph_skill(
    ctx: typer.Context,
    out: Path | None = typer.Option(None, "--out", help="Write the SKILL.md here"),
) -> None:
    """Emit the single host-neutral graph skill (replaces per-assistant skill files)."""
    from uloop.graph import GRAPH_SKILL_NAME, render_graph_skill

    body = render_graph_skill()
    if out is not None:
        target = out / "SKILL.md" if out.is_dir() else out
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        _emit(
            {"skill": GRAPH_SKILL_NAME, "written": str(target)}, as_json=ctx.obj.get("json", False)
        )
        return
    if ctx.obj.get("json", False):
        _emit({"skill": GRAPH_SKILL_NAME, "body": body}, as_json=True)
        return
    console.print(body)
