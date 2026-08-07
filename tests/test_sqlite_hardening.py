"""
Tests for SQLite concurrency hardening (WAL mode + busy timeout),
introduced because Phase 6 added real parallel job execution -- multiple
threads writing to the same jobs.db / state.db.

Honesty note: this sandbox's filesystem did not reproduce a "database is
locked" failure even without hardening (fast local disk + SQLite's own
default ~5s busy timeout absorbed this test's contention level). These
tests verify the hardening is genuinely active and that real concurrent
load completes cleanly under it -- they do not claim to have reproduced
a pre-fix failure.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from uloop.memory.store import StateStore
from uloop.models import FinalStatus, Phase, RunRecord
from uloop.orchestration.models import JobRecord
from uloop.orchestration.store import JobStore


def test_jobstore_enables_wal_mode(tmp_path: Path):
    store = JobStore(tmp_path / "jobs.db")
    with store.engine.connect() as conn:
        mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert str(mode).lower() == "wal"


def test_jobstore_sets_busy_timeout(tmp_path: Path):
    store = JobStore(tmp_path / "jobs.db")
    with store.engine.connect() as conn:
        timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()
    assert int(timeout) >= 10_000


def test_statestore_enables_wal_mode(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    with store.engine.connect() as conn:
        mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert str(mode).lower() == "wal"


def test_statestore_sets_busy_timeout(tmp_path: Path):
    store = StateStore(tmp_path / "state.db")
    with store.engine.connect() as conn:
        timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()
    assert int(timeout) >= 10_000


def test_jobstore_survives_concurrent_writes_from_many_threads(tmp_path: Path):
    """10 threads x 30 writes each against one jobs.db, no coordination
    beyond the store's own session-per-call pattern. Must complete with
    zero errors under WAL."""
    store = JobStore(tmp_path / "jobs.db")
    errors: list[tuple[int, str]] = []

    def writer(n: int) -> None:
        try:
            for i in range(30):
                job = JobRecord(graph_id="g", title=f"t{n}-{i}", goal="g", assigned_agent="a")
                store.save_job(job)
        except Exception as exc:  # noqa: BLE001 -- collecting for assertion, not swallowing
            errors.append((n, str(exc)))

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == [], f"concurrent writes failed: {errors}"


def test_statestore_survives_concurrent_writes_from_many_threads(tmp_path: Path):
    """The run-state database is written far more often than jobs.db
    during real parallel execution (every phase transition, every
    checkpoint) -- this is the higher-traffic path to prove."""
    store = StateStore(tmp_path / "state.db")
    errors: list[tuple[int, str]] = []

    def writer(n: int) -> None:
        try:
            for i in range(20):
                run = RunRecord(
                    run_id=f"run_{n}_{i}",
                    goal="g",
                    host_id="prompt_file",
                    status=FinalStatus.RUNNING,
                    phase=Phase.BOUNDED_EXECUTION,
                )
                store.save_run(run)
                store.checkpoint(run)
        except Exception as exc:  # noqa: BLE001
            errors.append((n, str(exc)))

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    start = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    elapsed = time.time() - start

    assert errors == [], f"concurrent state writes failed: {errors}"
    assert elapsed < 25, "concurrent writes took suspiciously long -- possible lock contention"


def test_hardening_is_safe_on_in_memory_engine():
    """harden_sqlite_engine must not raise on a non-file-backed engine
    (":memory:") -- WAL is meaningless there but should be a harmless
    no-op rather than an error."""
    from sqlalchemy import create_engine

    from uloop.sqlite_utils import harden_sqlite_engine

    engine = create_engine("sqlite:///:memory:", future=True)
    harden_sqlite_engine(engine)
    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1").scalar()
