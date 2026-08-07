"""Phase ordering for the Universal Loop graph."""

from __future__ import annotations

from uloop.models import Phase

PHASE_ORDER: list[Phase] = [
    Phase.INTAKE,
    Phase.HOST_DETECTION,
    Phase.CAPABILITY_NEGOTIATION,
    Phase.REPOSITORY_DISCOVERY,
    Phase.GOAL_NORMALISATION,
    Phase.ACCEPTANCE_CRITERIA,
    Phase.RISK_CLASSIFICATION,
    Phase.SKILL_SELECTION,
    Phase.DESIGN_CLASSIFICATION,
    Phase.PLAN,
    Phase.WORKTREE_CREATION,
    Phase.BOUNDED_EXECUTION,
    Phase.EVIDENCE_COLLECTION,
    Phase.DETERMINISTIC_VERIFICATION,
    Phase.CRITIC_REVIEW,
    Phase.PROGRESS_MEASUREMENT,
    Phase.REPAIR_OR_ESCALATE,
    Phase.FINAL_VERIFICATION,
    Phase.MEMORY_COMPACTION,
    Phase.REPORT,
    Phase.COMPLETE,
]


def next_phase(current: Phase) -> Phase | None:
    if current in (Phase.PAUSED, Phase.APPROVAL_REQUIRED, Phase.COMPLETE):
        return None
    try:
        idx = PHASE_ORDER.index(current)
    except ValueError:
        return None
    if idx + 1 >= len(PHASE_ORDER):
        return None
    return PHASE_ORDER[idx + 1]


def phase_index(phase: Phase) -> int:
    try:
        return PHASE_ORDER.index(phase)
    except ValueError:
        return -1
