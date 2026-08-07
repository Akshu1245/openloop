from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from uloop.orchestration.models import JobRecord, JobStatus, TaskGraph
from uloop.sqlite_utils import ensure_schema_version, harden_sqlite_engine


class Base(DeclarativeBase):
    pass


class GraphRow(Base):
    __tablename__ = "task_graphs"
    graph_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JobRow(Base):
    __tablename__ = "jobs"
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    graph_id: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JobStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{db_path.as_posix()}", future=True)
        harden_sqlite_engine(self.engine)
        Base.metadata.create_all(self.engine)
        ensure_schema_version(self.engine, version=1)
        self.Session = sessionmaker(self.engine, expire_on_commit=False)

    def save_graph(self, graph: TaskGraph) -> None:
        graph.updated_at = datetime.now(UTC)
        with Session(self.engine) as session:
            row = session.get(GraphRow, graph.graph_id)
            payload = graph.model_dump_json()
            if row is None:
                session.add(GraphRow(graph_id=graph.graph_id, payload=payload, status=graph.status, updated_at=graph.updated_at))
            else:
                row.payload = payload
                row.status = graph.status
                row.updated_at = graph.updated_at
            for job in graph.jobs:
                job_row = session.get(JobRow, job.job_id)
                job_payload = job.model_dump_json()
                if job_row is None:
                    session.add(JobRow(job_id=job.job_id, graph_id=graph.graph_id, payload=job_payload, status=job.status.value, updated_at=graph.updated_at))
                else:
                    job_row.payload = job_payload
                    job_row.status = job.status.value
                    job_row.updated_at = graph.updated_at
            session.commit()

    def get_graph(self, graph_id: str) -> TaskGraph | None:
        with Session(self.engine) as session:
            row = session.get(GraphRow, graph_id)
            return TaskGraph.model_validate_json(row.payload) if row else None

    def list_graphs(self, limit: int = 50) -> list[TaskGraph]:
        with Session(self.engine) as session:
            rows = session.scalars(select(GraphRow).order_by(GraphRow.updated_at.desc()).limit(limit)).all()
            return [TaskGraph.model_validate_json(row.payload) for row in rows]

    def get_job(self, job_id: str) -> JobRecord | None:
        with Session(self.engine) as session:
            row = session.get(JobRow, job_id)
            return JobRecord.model_validate_json(row.payload) if row else None

    def list_jobs(self, graph_id: str | None = None) -> list[JobRecord]:
        with Session(self.engine) as session:
            statement = select(JobRow).order_by(JobRow.updated_at.desc())
            if graph_id:
                statement = statement.where(JobRow.graph_id == graph_id)
            rows = session.scalars(statement).all()
            return [JobRecord.model_validate_json(row.payload) for row in rows]

    def save_job(self, job: JobRecord) -> JobRecord:
        """Persist a full JobRecord, including fields set_job_status does
        not touch (evidence, parent_run_id, handoff)."""
        now = datetime.now(UTC)
        with Session(self.engine) as session:
            row = session.get(JobRow, job.job_id)
            payload = job.model_dump_json()
            if row is None:
                session.add(
                    JobRow(
                        job_id=job.job_id,
                        graph_id=job.graph_id,
                        payload=payload,
                        status=job.status.value,
                        updated_at=now,
                    )
                )
            else:
                row.payload = payload
                row.status = job.status.value
                row.updated_at = now
            session.commit()
        return job

    def set_job_status(self, job_id: str, status: JobStatus, *, failure_reason: str | None = None) -> JobRecord:
        job = self.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        job.status = status
        job.failure_reason = failure_reason
        now = datetime.now(UTC)
        if status == JobStatus.RUNNING:
            job.started_at = now
            job.attempt_count += 1
        if status in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}:
            job.ended_at = now
        with Session(self.engine) as session:
            row = session.get(JobRow, job_id)
            if row is None:
                raise KeyError(job_id)
            row.payload = job.model_dump_json()
            row.status = job.status.value
            row.updated_at = now
            session.commit()
        return job
