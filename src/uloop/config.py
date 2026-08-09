"""Configuration loading for Universal Loop."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from uloop.models import AutonomyLevel, IntelligenceMode, Strategy

ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def repl(m: re.Match[str]) -> str:
            return os.environ.get(m.group(1), m.group(2) if m.group(2) is not None else "")

        return ENV_PATTERN.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


class IntelligenceConfig(BaseModel):
    mode: IntelligenceMode = IntelligenceMode.HOST_NATIVE
    inherit_authentication: bool = True
    inherit_model: bool = True
    external_calls: bool = False
    external_model_calls: bool = False
    provider_fallback: bool = False
    external_provider: str | None = None
    external_model: str | None = None
    model: str = "inherited"


class AutonomyConfig(BaseModel):
    level: AutonomyLevel = AutonomyLevel.L2
    safe_mode: bool = True
    l3_min_readiness: int = 85
    allow_unattended: bool = False


class BudgetConfig(BaseModel):
    max_iterations: int = 8
    max_duration_minutes: int = 120
    max_changed_files: int = 80
    max_changed_lines: int = 5000
    max_usd_per_run: float | None = None  # only enforced when cost available
    no_progress_streak: int = 2
    # Context cost is the real cost driver: bound the prompt, not just the loop.
    max_prompt_tokens: int = 24000
    context_ledger_mb: float = 64.0


class HitlConfig(BaseModel):
    safe_mode: bool = True
    gates: list[str] = Field(
        default_factory=lambda: [
            "dependency_install",
            "destructive_file_ops",
            "database_migration",
            "auth_change",
            "billing_change",
            "external_message",
            "package_publish",
            "pr_merge",
            "protected_branch_push",
            "cloud_deploy",
            "production_access",
            "secret_access",
            "enable_external_mode",
            "budget_exceeded",
        ]
    )


class HostConfig(BaseModel):
    default: str = "auto"
    preferred_order: list[str] = Field(
        default_factory=lambda: [
            "claude_code",
            "codex",
            "gemini",
            "opencode",
            "jcode",
            "goose",
            "aider",
            "openhands",
            "agent_zero",
            "hermes",
            "openclaw",
            "voltagent",
            "subprocess",
            "prompt_file",
        ]
    )
    timeout_seconds: int = 1800



class OrchestrationConfig(BaseModel):
    enabled: bool = True
    max_parallel_jobs: int = 3
    require_discovery_answers: bool = True
    independent_review_for_medium_risk: bool = True
    jobs_db: str = ".loop/jobs.db"


class ResearchConfig(BaseModel):
    """Source-grounded research settings.

    No third-party service is mandatory. If searxng_url is unset and no
    local document directory exists, research reports honestly that no
    provider is available rather than returning empty results.
    """

    enabled: bool = True
    searxng_url: str | None = None
    local_documents: str = ".loop/research-sources"
    max_queries: int = 6
    results_per_query: int = 8
    max_sources: int = 40
    reports_dir: str = ".loop/research"


class DesignConfig(BaseModel):
    enabled: bool = True
    catalog_path: str = ".loop/design-catalog"
    max_references: int = 3
    require_screenshots: bool = True
    auto_fetch_catalog: bool = False  # opt-in; otherwise use bundled/pinned subset


class VerifyConfig(BaseModel):
    run_format: bool = True
    run_lint: bool = True
    lint_required: bool = False  # optional by default; failure → warning when False
    run_typecheck: bool = True
    typecheck_required: bool = False
    run_unit_tests: bool = True
    unit_tests_required: bool = True
    run_build: bool = False
    build_required: bool = False
    run_secret_scan: bool = True
    secret_scan_required: bool = False
    run_semgrep: bool = True
    semgrep_required: bool = False
    run_trivy: bool = True
    trivy_required: bool = False
    run_a11y: bool = True
    a11y_required: bool = False
    anti_cheat: bool = True
    anti_cheat_required: bool = True
    block_unavailable_required: bool = True


class PathsConfig(BaseModel):
    loop_dir: str = ".loop"
    runs: str = ".loop/runs"
    worktrees: str = ".loop/worktrees"
    evidence: str = ".loop/evidence"
    memory: str = ".loop/memory"
    decisions: str = ".loop/decisions"
    failures: str = ".loop/failures"
    skills_source: str = ".loop/skills-source"
    design_catalog: str = ".loop/design-catalog"
    state_db: str = ".loop/state.db"


class TrustedSourcesConfig(BaseModel):
    allow_network: bool = False
    allowlists: list[str] = Field(
        default_factory=lambda: [
            "https://github.com/VoltAgent/awesome-design-md",
        ]
    )
    secret_path_blocklist: list[str] = Field(
        default_factory=lambda: [
            ".ssh",
            ".aws",
            ".gnupg",
            "AppData/Roaming/Browser",
            ".env",
            "credentials.json",
            "id_rsa",
        ]
    )


class LoopConfig(BaseModel):
    project_root: Path = Field(default_factory=Path.cwd)
    intelligence: IntelligenceConfig = Field(default_factory=IntelligenceConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    hitl: HitlConfig = Field(default_factory=HitlConfig)
    host: HostConfig = Field(default_factory=HostConfig)
    orchestration: OrchestrationConfig = Field(default_factory=OrchestrationConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)
    design: DesignConfig = Field(default_factory=DesignConfig)
    verify: VerifyConfig = Field(default_factory=VerifyConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    trusted_sources: TrustedSourcesConfig = Field(default_factory=TrustedSourcesConfig)
    strategy: Strategy = Strategy.NATIVE
    notify_webhook: str | None = None
    pattern: str | None = None

    def resolve(self, *parts: str) -> Path:
        return (self.project_root.joinpath(*parts)).resolve()

    def ensure_dirs(self) -> None:
        for key in (
            self.paths.loop_dir,
            self.paths.runs,
            self.paths.worktrees,
            self.paths.evidence,
            self.paths.memory,
            self.paths.decisions,
            self.paths.failures,
            self.paths.skills_source,
            self.paths.design_catalog,
            ".design-intelligence",
        ):
            self.resolve(key).mkdir(parents=True, exist_ok=True)


def default_config_dict() -> dict[str, Any]:
    data = LoopConfig().model_dump(mode="json")
    data.pop("project_root", None)
    return data


def load_config(project_root: Path | None = None, config_path: Path | None = None) -> LoopConfig:
    root = (project_root or Path.cwd()).resolve()
    path = config_path or (root / ".loop" / "config.yaml")
    data: dict[str, Any] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data = _expand_env(raw)
    # Allow env override for intelligence mode
    mode_env = os.environ.get("LOOP_INTELLIGENCE_MODE")
    if mode_env:
        data.setdefault("intelligence", {})["mode"] = mode_env
    cfg = LoopConfig(project_root=root, **{k: v for k, v in data.items() if k != "project_root"})
    return cfg


def write_default_config(project_root: Path) -> Path:
    loop_dir = project_root / ".loop"
    loop_dir.mkdir(parents=True, exist_ok=True)
    path = loop_dir / "config.yaml"
    if not path.exists():
        example = Path(__file__).resolve().parents[2] / "config.yaml.example"
        if example.exists():
            path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            yaml.safe_dump(default_config_dict(), path.open("w", encoding="utf-8"), sort_keys=False)
    return path
