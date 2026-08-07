"""Loop Readiness Score (0–100)."""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from uloop.config import load_config
from uloop.hosts.registry import detect_all
from uloop.models import AutonomyLevel

#: Designed maximum for every scored category. `compute_readiness` normalizes
#: the raw sum against the sum of these weights instead of clipping at 100, so
#: adding a new category can never silently inflate (or hide) a weak repo.
CATEGORY_WEIGHTS: dict[str, int] = {
    "configuration": 10,
    "state_storage": 10,
    "host_detection": 15,
    "worktree_support": 10,
    "verification": 10,
    "security_tooling": 10,
    "skills": 5,
    "design_pipeline": 5,
    "approvals_budgets": 10,
    "resume": 5,
    "parallel_engine": 5,
    "multi_agent": 5,
    "tests_docs": 10,
}

#: Minimum security-tooling score required before unattended (L3) autonomy is
#: offered. Without at least one secret scanner, unattended runs can push
#: credentials; readiness must never advertise L3 in that state.
L3_MIN_SECURITY_SCORE = 4


def _package_dir() -> Path:
    """Directory containing the installed `uloop` package.

    Works for both the src/ development layout and a wheel installed into
    site-packages, where `parents[3]` is not the repository root.
    """
    return Path(__file__).resolve().parents[1]


def _repo_root() -> Path | None:
    """Repository root when running from a source checkout, else None."""
    for candidate in _package_dir().resolve().parents:
        if (candidate / "pyproject.toml").is_file() or (candidate / ".git").exists():
            return candidate
    return None


def _defaults_dir() -> Path | None:
    """Locate bundled `.loop-defaults`, in-package or in the repo checkout."""
    for base in (_package_dir(), _repo_root()):
        if base is None:
            continue
        candidate = base / ".loop-defaults"
        if candidate.is_dir():
            return candidate
    return None


@dataclass
class ReadinessReport:
    score: int
    categories: dict[str, int] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    top_actions: list[str] = field(default_factory=list)
    safe_autonomy: str = "L1"


def _tool_on_path(name: str) -> bool:
    if shutil.which(name):
        return True
    # Also check active virtualenv Scripts/bin
    import sys

    for sub in ("Scripts", "bin"):
        candidate = Path(sys.prefix) / sub / (name + (".exe" if sub == "Scripts" else ""))
        if candidate.exists():
            return True
    return False


def _score_resume(pkg_dir: Path) -> int:
    """Real check, not a constant: does resume/checkpoint correctness
    actually have the concurrency hardening (WAL + busy timeout) it
    depends on wired into both backing stores?"""
    orchestration_store = pkg_dir / "orchestration" / "store.py"
    memory_store = pkg_dir / "memory" / "store.py"

    def _hardened(path: Path) -> bool:
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
        return "harden_sqlite_engine" in text

    hardened_count = sum(_hardened(p) for p in (orchestration_store, memory_store))
    if hardened_count == 2:
        return 5
    if hardened_count == 1:
        return 2
    return 0


def _score_parallel_engine() -> int:
    """Full credit only if the dispatcher module actually imports AND its
    constructor still matches the signature production code calls it
    with (project_root, store) -- catching a silent breaking rename, not
    just import success."""
    import importlib.util
    import inspect

    if importlib.util.find_spec("uloop.orchestration.dispatcher") is None:
        return 0
    try:
        from uloop.orchestration.dispatcher import JobDispatcher

        sig = inspect.signature(JobDispatcher.__init__)
        params = list(sig.parameters)
        if "project_root" in params and "store" in params and hasattr(JobDispatcher, "run_graph_parallel"):
            return 5
        return 3
    except Exception:  # noqa: BLE001 -- readiness checks must never crash `loop doctor`
        return 3


def _score_multi_agent(pkg_dir: Path) -> int:
    agent_defs = pkg_dir / "agent_defs"
    if not agent_defs.is_dir():
        return 0
    count = len(list(agent_defs.glob("*.md")))
    if count >= 3:
        return 5
    if count >= 1:
        return 2
    return 0


def compute_readiness(project_root: Path) -> ReadinessReport:
    cfg = load_config(project_root)
    cats: dict[str, int] = {}
    blockers: list[str] = []
    warnings: list[str] = []
    actions: list[str] = []

    # configuration (10)
    conf = 0
    if (project_root / ".loop" / "config.yaml").exists():
        conf += 7
    else:
        blockers.append("Missing .loop/config.yaml — run loop init")
        actions.append("Run `loop init`")
    if cfg.intelligence.mode.value == "host_native" and not cfg.intelligence.provider_fallback:
        conf += 3
    cats["configuration"] = conf

    # state storage (10)
    state = 0
    if (project_root / ".loop").exists():
        state += 4
    db = project_root / cfg.paths.state_db
    # writable check: the .loop dir itself, and the state DB's parent dir
    # (which may differ if paths.state_db points elsewhere via config).
    try:
        (project_root / ".loop").mkdir(parents=True, exist_ok=True)
        db.parent.mkdir(parents=True, exist_ok=True)
        state += 6
    except OSError:
        blockers.append(f"Cannot write state directory for {db}")
    cats["state_storage"] = state

    # host detection + prompt-file (15)
    host_score = 0
    results = asyncio.run(detect_all(project_root))
    available = [d for d, _ in results if d.available]
    if any(d.host_id == "prompt_file" for d in available):
        host_score += 8
    else:
        blockers.append("prompt_file host unavailable (should be impossible)")
    native = [d for d in available if d.host_id not in ("prompt_file", "subprocess", "mcp", "acp")]
    if native:
        host_score += 7
    else:
        warnings.append("No native coding-agent CLI detected; prompt-file fallback will be used")
        actions.append("Install Claude Code, Codex, Gemini, or OpenCode for native host mode")
    cats["host_detection"] = host_score

    # worktree (10)
    wt = 10 if _tool_on_path("git") else 0
    if wt == 0:
        blockers.append("git not on PATH")
        actions.append("Install Git")
    cats["worktree_support"] = wt

    # verification discovery (10)
    ver = 2
    for tool, pts in (("pytest", 3), ("ruff", 2), ("npm", 2), ("mypy", 1)):
        if _tool_on_path(tool):
            ver += pts
    cats["verification"] = min(10, ver)
    if ver < 5:
        warnings.append("Limited verification tooling on PATH")
        actions.append("Install pytest/ruff or project test runner")

    # security tooling (10)
    sec = 0
    for tool, pts in (("gitleaks", 4), ("semgrep", 3), ("trivy", 3)):
        if _tool_on_path(tool):
            sec += pts
        else:
            warnings.append(f"{tool} not installed")
    if sec < 4:
        actions.append("Install Gitleaks")
    cats["security_tooling"] = sec

    # skills (5)
    pkg_dir = _package_dir()
    defaults_dir = _defaults_dir()
    skills_dir = project_root / ".loop" / "skills-source"
    has_local_skills = skills_dir.is_dir() and any(skills_dir.rglob("SKILL.md"))
    has_default_skills = defaults_dir is not None and (defaults_dir / "skills-source").is_dir()
    sk = 5 if has_local_skills or has_default_skills else 1
    cats["skills"] = sk
    if sk < 5:
        warnings.append("No skills source found; agents run without reusable skills")

    # design pipeline (5)
    design = 3 if (pkg_dir / "design").is_dir() else 0
    if (project_root / ".loop" / "design-catalog").is_dir() or (
        defaults_dir is not None and (defaults_dir / "design-catalog").is_dir()
    ):
        design = 5
    cats["design_pipeline"] = design

    # approval gates + budgets (10)
    hitl = 5 if cfg.hitl.safe_mode else 2
    bud = 5 if cfg.budget.max_iterations > 0 else 0
    cats["approvals_budgets"] = hitl + bud

    # resume (5) -- previously a hardcoded constant ("SQLite checkpoints
    # implemented") with no actual check behind it. Now verifies the
    # concurrency hardening (WAL + busy timeout) that resume/checkpoint
    # correctness under parallel execution actually depends on is wired
    # into both stores that back it.
    cats["resume"] = _score_resume(pkg_dir)

    # parallel execution engine (5) -- Phase 6 headline feature; previously
    # had no readiness category at all.
    cats["parallel_engine"] = _score_parallel_engine()

    # multi-agent role definitions (5) -- same gap for the agent-role system.
    cats["multi_agent"] = _score_multi_agent(pkg_dir)

    # tests/docs of uloop itself (10) — project under test may vary
    docs = 0
    repo_root = _repo_root()
    if repo_root is not None and (repo_root / "README.md").is_file():
        docs += 5
    if repo_root is not None and (repo_root / "tests").is_dir():
        docs += 5
    if docs == 0:
        # Installed as a wheel: no checkout to inspect, but a resolvable
        # distribution version is evidence of a packaged, tested release.
        try:
            from importlib.metadata import version

            version("universal-loop")
            docs = 8
        except Exception:  # noqa: BLE001 -- readiness must never crash
            docs = 0
    cats["tests_docs"] = docs

    # Normalize against the designed weights rather than clipping at 100.
    # Clipping let a repo with zero security tooling still report 99/100 and
    # slip past the L3 gate; normalization keeps every category honest.
    for name, value in cats.items():
        cats[name] = max(0, min(CATEGORY_WEIGHTS.get(name, value), value))
    max_total = sum(CATEGORY_WEIGHTS.get(name, value) for name, value in cats.items())
    total = round(100 * sum(cats.values()) / max_total) if max_total else 0

    # unique top 3 actions
    top: list[str] = []
    for a in actions:
        if a not in top:
            top.append(a)
        if len(top) >= 3:
            break
    if len(top) < 3 and sec < 7:
        top.append("Configure browser/accessibility testing when UI work is in scope")
    if len(top) < 3:
        top.append("Add repository-specific acceptance rules under .loop/")

    l3_security_ok = cats["security_tooling"] >= L3_MIN_SECURITY_SCORE
    if not l3_security_ok:
        warnings.append(
            "Unattended (L3) autonomy withheld: install a secret scanner "
            "(gitleaks) before running without review"
        )
    if (
        total >= cfg.autonomy.l3_min_readiness
        and not blockers
        and cfg.autonomy.allow_unattended
        and l3_security_ok
    ):
        safe = AutonomyLevel.L3.value
    elif total >= 50 and not any("config.yaml" in b for b in blockers):
        safe = AutonomyLevel.L2.value
    else:
        safe = AutonomyLevel.L1.value

    return ReadinessReport(
        score=total,
        categories=cats,
        blockers=blockers,
        warnings=warnings,
        top_actions=top[:3],
        safe_autonomy=safe,
    )
