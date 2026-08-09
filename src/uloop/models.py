"""Shared Pydantic models for the Universal Loop control plane."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str = "run") -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class IntelligenceMode(str, Enum):
    HOST_NATIVE = "host_native"
    HYBRID = "hybrid"
    EXTERNAL = "external"


class AutonomyLevel(str, Enum):
    L1 = "L1"  # report-only
    L2 = "L2"  # assisted HITL
    L3 = "L3"  # unattended


class Strategy(str, Enum):
    NATIVE = "native"
    MAKER_CRITIC = "maker-critic"
    CANDIDATES = "candidates"
    HYBRID = "hybrid"


class Phase(str, Enum):
    INTAKE = "INTAKE"
    HOST_DETECTION = "HOST_DETECTION"
    CAPABILITY_NEGOTIATION = "CAPABILITY_NEGOTIATION"
    REPOSITORY_DISCOVERY = "REPOSITORY_DISCOVERY"
    GOAL_NORMALISATION = "GOAL_NORMALISATION"
    ACCEPTANCE_CRITERIA = "ACCEPTANCE_CRITERIA"
    RISK_CLASSIFICATION = "RISK_CLASSIFICATION"
    SKILL_SELECTION = "SKILL_SELECTION"
    DESIGN_CLASSIFICATION = "DESIGN_CLASSIFICATION"
    PLAN = "PLAN"
    WORKTREE_CREATION = "WORKTREE_CREATION"
    BOUNDED_EXECUTION = "BOUNDED_EXECUTION"
    EVIDENCE_COLLECTION = "EVIDENCE_COLLECTION"
    DETERMINISTIC_VERIFICATION = "DETERMINISTIC_VERIFICATION"
    CRITIC_REVIEW = "CRITIC_REVIEW"
    PROGRESS_MEASUREMENT = "PROGRESS_MEASUREMENT"
    REPAIR_OR_ESCALATE = "REPAIR_OR_ESCALATE"
    FINAL_VERIFICATION = "FINAL_VERIFICATION"
    MEMORY_COMPACTION = "MEMORY_COMPACTION"
    REPORT = "REPORT"
    COMPLETE = "COMPLETE"
    PAUSED = "PAUSED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


class FinalStatus(str, Enum):
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    APPROVAL_REQUIRED = "approval_required"
    WAITING_FOR_HOST = "waiting_for_host"
    BLOCKED_BY_HOST_CAPABILITY = "blocked_by_host_capability"
    BLOCKED_BY_MISSING_DEPENDENCY = "blocked_by_missing_dependency"
    BLOCKED_BY_VERIFICATION = "blocked_by_verification"
    BUDGET_EXCEEDED = "budget_exceeded"
    NO_PROGRESS = "no_progress"
    CANCELLED = "cancelled"
    FAILED_SAFELY = "failed_safely"
    RUNNING = "running"
    PAUSED = "paused"


class SystemCriterion(BaseModel):
    """Loop/control-plane milestones — never alone declare goal complete."""

    description: str
    required: bool = True
    passed: bool | None = None


class GoalCriterion(BaseModel):
    """Goal completion criteria verified against repo evidence."""

    description: str
    verifier: str  # implementation_changed | path_affected | tests | verification | ...
    required: bool = True
    passed: bool | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class HostCapabilities(BaseModel):
    interactive: bool = False
    non_interactive: bool = False
    structured_output: bool = False
    structured_events: bool = False
    session_resume: bool = False
    active_model_detection: bool = False
    subagents: bool = False
    skills: bool = False
    hooks: bool = False
    plugins: bool = False
    mcp: bool = False
    acp: bool = False
    browser: bool = False
    native_worktrees: bool = False
    token_reporting: bool = False
    cost_reporting: bool = False
    prompt_file: bool = True
    headless_cli: bool = False


class DetectionResult(BaseModel):
    host_id: str
    available: bool
    binary: str | None = None
    version: str | None = None
    model: str = "inherited"
    notes: list[str] = Field(default_factory=list)
    ambiguity: list[str] = Field(default_factory=list)
    error: str | None = None


class HostTask(BaseModel):
    run_id: str
    phase: Phase
    goal_summary: str
    bounded_task: str
    allowed_files: list[str] = Field(default_factory=list)
    prohibited_files: list[str] = Field(default_factory=list)
    project_facts: list[str] = Field(default_factory=list)
    architecture_decisions: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # Durable, evidence-backed project context (uloop.context.files) rendered
    # into the prompt, plus handles of stored artifacts the host slices with
    # `loop context peek` instead of having them pasted inline.
    context_files: list[str] = Field(default_factory=list)
    context_block: str | None = None
    context_variables: list[str] = Field(default_factory=list)
    context_index: str | None = None
    # Env overrides for the isolated per-run host-home skill projection
    # (see hosts/skill_projection.py) — e.g. {"CODEX_HOME": "/path/to/.loop/worktrees/<run>/host-home/codex"}.
    host_home_env: dict[str, str] = Field(default_factory=dict)
    # Knowledge Graph plane (uloop.graph): a pre-answered, evidence-tagged
    # architectural briefing rendered into the prompt for *every* host, so a
    # host without skill/tool support still receives the project graph.
    graph_block: str | None = None
    graph_source: str | None = None
    design_rules: list[str] = Field(default_factory=list)
    previous_failure: str | None = None
    required_evidence: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    permitted_commands: list[str] = Field(default_factory=list)
    prohibited_actions: list[str] = Field(default_factory=list)
    stop_condition: str = "Stop when success criteria are met or blocked."
    worktree_path: str | None = None
    prompt_path: str | None = None


class PreparedHostTask(BaseModel):
    task: HostTask
    command: list[str] | None = None
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    prompt_path: str | None = None
    session_id: str | None = None
    mode: str = "prompt_file"  # prompt_file | subprocess | native


class HostExecutionResult(BaseModel):
    """Structured native-host execution accounting."""

    attempted: bool = False
    executed: bool = False
    ok: bool = False
    fallback_used: bool = False
    command: list[str] | None = None
    exit_code: int | None = None
    stdout_path: str | None = None
    stderr_path: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    session_id: str | None = None
    reason: str | None = None

    @classmethod
    def from_process(
        cls,
        *,
        attempted: bool,
        executed: bool,
        exit_code: int | None,
        fallback_used: bool,
        command: list[str] | None = None,
        stdout_path: str | None = None,
        stderr_path: str | None = None,
        changed_files: list[str] | None = None,
        session_id: str | None = None,
        reason: str | None = None,
    ) -> HostExecutionResult:
        # ok only when a process ran and exited 0 — never ok on non-zero exit
        ok = bool(executed and exit_code == 0)
        return cls(
            attempted=attempted,
            executed=executed,
            ok=ok,
            fallback_used=fallback_used,
            command=command,
            exit_code=exit_code,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            changed_files=list(changed_files or []),
            session_id=session_id,
            reason=reason,
        )


class HostResult(BaseModel):
    ok: bool
    session_id: str | None = None
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    claimed_complete: bool = False
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    cost_source: str = "unavailable"  # exact | estimated | unavailable
    artifacts: list[str] = Field(default_factory=list)
    error: str | None = None
    used_fallback: bool = False
    # Explicit execution accounting (used_fallback kept for compatibility)
    attempted: bool = False
    executed: bool = False
    fallback_used: bool = False
    reason: str | None = None
    command: list[str] | None = None
    stdout_path: str | None = None
    stderr_path: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    execution: HostExecutionResult | None = None
    # Structured failure classification (see hosts/codex_env.classify_cli_error,
    # hosts/gemini_env.classify_cli_error). raw_exit_reason is the mechanical
    # "native_exit_N" / fallback marker; classified_reason is the best-effort
    # semantic category (quota_exhausted, authentication_required, etc.).
    # Both are kept so a failed classification never hides the raw signal.
    raw_exit_reason: str | None = None
    classified_reason: str | None = None
    retry_after: str | None = None
    # Execution timing/interruption accounting (additive; existing callers
    # unaffected since these default to None/False).
    duration_seconds: float | None = None
    timed_out: bool = False
    cancelled: bool = False


class HostEvidence(BaseModel):
    session_id: str | None = None
    files_touched: list[str] = Field(default_factory=list)
    logs: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class ProgressSnapshot(BaseModel):
    iteration: int = 0
    acceptance_passed: int = 0
    acceptance_failed: int = 0
    acceptance_pending: int = 0
    acceptance_total: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    build_ok: bool | None = None
    security_findings: int = 0
    a11y_findings: int = 0
    design_findings: int = 0
    changed_files: int = 0
    changed_lines: int = 0
    unexplained_scope_growth: bool = False
    repeated_errors: int = 0
    score: float = 0.0
    implementation_changed: bool = False


class VerificationResult(BaseModel):
    ok: bool
    checks: dict[str, Any] = Field(default_factory=dict)
    failures: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    anti_cheat_violations: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)


class ApprovalRequest(BaseModel):
    gate: str
    reason: str
    risk: str = "medium"
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class RunRecord(BaseModel):
    run_id: str = Field(default_factory=lambda: new_id("run"))
    goal: str
    status: FinalStatus = FinalStatus.RUNNING
    phase: Phase = Phase.INTAKE
    host_id: str = "auto"
    strategy: Strategy = Strategy.NATIVE
    intelligence_mode: IntelligenceMode = IntelligenceMode.HOST_NATIVE
    model: str = "inherited"
    worktree: str | None = None
    branch: str | None = None
    iteration: int = 0
    max_iterations: int = 8
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    acceptance: list[str] = Field(default_factory=list)  # backward-compat: goal descriptions
    system_criteria: list[SystemCriterion] = Field(default_factory=list)
    goal_criteria: list[GoalCriterion] = Field(default_factory=list)
    plan: list[str] = Field(default_factory=list)
    progress_history: list[ProgressSnapshot] = Field(default_factory=list)
    pending_approval: ApprovalRequest | None = None
    final_report_path: str | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
