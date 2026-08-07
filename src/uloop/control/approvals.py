"""Human-in-the-loop approval gates."""

from __future__ import annotations

from uloop.config import HitlConfig
from uloop.models import ApprovalRequest, FinalStatus, RunRecord

RISKY_ACTIONS = {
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
}


def needs_approval(hitl: HitlConfig, gate: str) -> bool:
    if not hitl.safe_mode:
        return gate in hitl.gates and gate in (
            "production_access",
            "secret_access",
            "enable_external_mode",
        )
    return gate in set(hitl.gates) or gate in RISKY_ACTIONS


def request_approval(run: RunRecord, gate: str, reason: str, risk: str = "high") -> RunRecord:
    run.pending_approval = ApprovalRequest(gate=gate, reason=reason, risk=risk)
    run.status = FinalStatus.APPROVAL_REQUIRED
    return run


def apply_decision(run: RunRecord, decision: str) -> RunRecord:
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve|reject")
    if not run.pending_approval:
        raise ValueError("no pending approval")
    if decision == "reject":
        run.status = FinalStatus.CANCELLED
        run.error = f"Rejected at gate {run.pending_approval.gate}"
        run.pending_approval = None
        return run
    run.pending_approval = None
    run.status = FinalStatus.RUNNING
    return run
