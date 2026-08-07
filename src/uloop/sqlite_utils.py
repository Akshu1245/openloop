"""
Shared SQLite hardening for concurrent access.

Phase 6 introduced real parallel job execution: multiple threads writing
to the same SQLite database file. Without WAL mode, SQLite's default
rollback-journal mode serializes writers more aggressively and can
surface "database is locked" errors under moderate contention even
within the DBAPI's own busy-timeout window. WAL mode allows one writer
concurrent with many readers, which matches this workload (short,
independent status-update writes from a handful of worker threads).

This is intentionally minimal: two PRAGMAs, applied consistently to every
connection via SQLAlchemy's connect event, not a new persistence layer.
"""

from __future__ import annotations

from sqlalchemy import Engine, event

# 30s is generous relative to the short writes this project makes
# (single-row upserts), while still failing fast enough that a genuinely
# stuck lock surfaces as an error rather than hanging indefinitely.
DEFAULT_BUSY_TIMEOUT_MS = 30_000


def harden_sqlite_engine(engine: Engine, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> Engine:
    """Enable WAL mode and a busy timeout on every connection made from
    this engine. Safe to call on an in-memory engine (":memory:") --
    WAL is a no-op there and the busy timeout is harmless.
    """

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            # NORMAL is the recommended synchronous level for WAL mode:
            # durable across application crashes, relies on WAL/checkpoint
            # for full crash safety rather than fsync-per-write, which
            # matters for the frequent small writes parallel jobs make.
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def ensure_schema_version(engine: Engine, version: int = 1) -> int:
    """Ensure a schema_version tracking table exists and contains the current version."""
    from datetime import UTC, datetime

    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                "  version INTEGER PRIMARY KEY, "
                "  updated_at TEXT NOT NULL"
                ")"
            )
        )
        res = conn.execute(text("SELECT MAX(version) FROM schema_version")).scalar()
        if res is None:
            conn.execute(
                text("INSERT INTO schema_version (version, updated_at) VALUES (:ver, :ts)"),
                {"ver": version, "ts": datetime.now(UTC).isoformat()},
            )
            res = version
        conn.commit()
        return int(res)

