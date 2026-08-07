"""Phase transition helpers with persistence."""

from __future__ import annotations

from typing import Any

from uloop.logging_setup import get_logger
from uloop.memory.store import StateStore
from uloop.models import FinalStatus, Phase, RunRecord

log = get_logger("transitions")


def transition(
    store: StateStore,
    run: RunRecord,
    to_phase: Phase,
    *,
    status: FinalStatus | None = None,
    event: str | None = None,
    payload: dict[str, Any] | None = None,
) -> RunRecord:
    prev = run.phase
    run.phase = to_phase
    if status is not None:
        run.status = status
    store.checkpoint(run)
    store.add_event(
        run.run_id,
        event or "phase_transition",
        {"from": prev.value, "to": to_phase.value, "status": run.status.value, **(payload or {})},
    )
    log.info("phase_transition", run_id=run.run_id, from_phase=prev.value, to_phase=to_phase.value)
    return run


def terminate(
    store: StateStore,
    run: RunRecord,
    status: FinalStatus,
    *,
    error: str | None = None,
    warning: str | None = None,
) -> RunRecord:
    run.status = status
    if error:
        run.error = error
    if warning:
        run.warnings.append(warning)
    if status not in (
        FinalStatus.RUNNING,
        FinalStatus.PAUSED,
        FinalStatus.APPROVAL_REQUIRED,
        FinalStatus.WAITING_FOR_HOST,
    ):
        run.phase = Phase.COMPLETE
        _cleanup_host_home(run)
    store.checkpoint(run)
    store.add_event(run.run_id, "terminate", {"status": status.value, "error": error})
    return run


def _cleanup_host_home(run: RunRecord) -> None:
    """Best-effort removal of the isolated per-run host-home skill
    projection (see hosts/skill_projection.py) once a run reaches a real
    terminal state. Never raises: a leftover directory is inert data under
    .loop/worktrees/<run_id>/host-home/ and will be swept by the normal
    stale-worktree cleanup path if this fails for any reason (e.g. a file
    still locked on Windows)."""
    path = run.metadata.get("host_home_path")
    if not path:
        return
    try:
        import shutil
        from pathlib import Path

        shutil.rmtree(Path(path), ignore_errors=True)
    except Exception:  # noqa: BLE001
        log.warning("host_home_cleanup_failed", run_id=run.run_id, path=str(path))
