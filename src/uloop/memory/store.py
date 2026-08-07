"""SQLite-backed persistent run state."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import DateTime, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from uloop.models import FinalStatus, Phase, RunRecord
from uloop.sqlite_utils import ensure_schema_version, harden_sqlite_engine


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(64), index=True)
    phase: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EventRow(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CheckpointRow(Base):
    __tablename__ = "checkpoints"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    phase: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StateStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{db_path.as_posix()}"
        self.engine = create_engine(url, future=True)
        harden_sqlite_engine(self.engine)
        Base.metadata.create_all(self.engine)
        ensure_schema_version(self.engine, version=1)
        self.Session = sessionmaker(self.engine, expire_on_commit=False)

    def save_run(self, run: RunRecord) -> None:
        run.updated_at = datetime.now(UTC)
        with Session(self.engine) as s:
            row = s.get(RunRow, run.run_id)
            payload = run.model_dump_json()
            if row is None:
                s.add(
                    RunRow(
                        run_id=run.run_id,
                        payload=payload,
                        status=run.status.value,
                        phase=run.phase.value,
                        updated_at=run.updated_at,
                    )
                )
            else:
                row.payload = payload
                row.status = run.status.value
                row.phase = run.phase.value
                row.updated_at = run.updated_at
            s.commit()

    def get_run(self, run_id: str) -> RunRecord | None:
        with Session(self.engine) as s:
            row = s.get(RunRow, run_id)
            if not row:
                return None
            return RunRecord.model_validate_json(row.payload)

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        with Session(self.engine) as s:
            rows = s.scalars(select(RunRow).order_by(RunRow.updated_at.desc()).limit(limit)).all()
            return [RunRecord.model_validate_json(r.payload) for r in rows]

    def add_event(self, run_id: str, kind: str, payload: dict[str, Any] | None = None) -> None:
        with Session(self.engine) as s:
            s.add(
                EventRow(
                    run_id=run_id,
                    kind=kind,
                    payload=json.dumps(payload or {}),
                    created_at=datetime.now(UTC),
                )
            )
            s.commit()

    def checkpoint(self, run: RunRecord) -> None:
        with Session(self.engine) as s:
            s.add(
                CheckpointRow(
                    run_id=run.run_id,
                    phase=run.phase.value,
                    payload=run.model_dump_json(),
                    created_at=datetime.now(UTC),
                )
            )
            s.commit()
        self.save_run(run)

    def latest_checkpoint(self, run_id: str) -> RunRecord | None:
        with Session(self.engine) as s:
            row = s.scalars(
                select(CheckpointRow)
                .where(CheckpointRow.run_id == run_id)
                .order_by(CheckpointRow.id.desc())
                .limit(1)
            ).first()
            if not row:
                return None
            return RunRecord.model_validate_json(row.payload)

    def set_status(self, run_id: str, status: FinalStatus, phase: Phase | None = None) -> RunRecord:
        run = self.get_run(run_id)
        if not run:
            raise KeyError(run_id)
        run.status = status
        if phase:
            run.phase = phase
        self.save_run(run)
        return run
