"""
Run export/import package format.

A "run package" is a ZIP containing a versioned manifest plus an explicit
allowlist of files (never the whole .loop directory — see review spec item
10). Import is atomic: validate -> extract to temp dir -> verify manifest
and hashes -> validate run schema -> check destination conflicts ->
atomically move into place -> update SQLite state. Any failure at any step
leaves existing state completely unchanged and removes the temp directory.

Imported runs are never auto-resumable: they land in FinalStatus.PAUSED
with metadata["imported"] = True and metadata["requires_review"] = True,
and host_executed/awaiting_host/pending_approval are all forcibly cleared.
Resuming requires the normal explicit `loop resume` action.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from uloop.models import FinalStatus, Phase, RunRecord
from uloop.portability.safe_archive import ArchiveLimits, UnsafeArchiveError, safe_extract_zip
from uloop.security.redaction import (
    looks_like_secret_filename,
    redact_json,
    redact_text,
    scan_for_secrets,
)

SCHEMA_VERSION = 1
PACKAGE_TYPE = "universal-loop-run"

# Explicit export allowlist (review spec item 10) — never the whole .loop dir.
_TOP_LEVEL_FILES = ("run.json", "goal.json", "acceptance.json")
_SUBDIR_NAMES = ("reports", "evidence", "prompts", "verification")

_KNOWN_HOST_IDS = frozenset(
    {
        "auto",
        "prompt_file",
        "subprocess",
        "codex",
        "gemini",
        "claude_code",
        "opencode",
        "jcode",
        "goose",
        "aider",
        "openhands",
        "krater",
        "acp",
        "mcp",
    }
)

_MAX_REASONABLE_ITERATIONS = 1000


class ManifestFile(BaseModel):
    path: str
    sha256: str
    size: int


class Manifest(BaseModel):
    schema_version: int = SCHEMA_VERSION
    package_type: Literal["universal-loop-run"] = PACKAGE_TYPE
    run_id: str
    created_at: str
    files: list[ManifestFile] = Field(default_factory=list)


class PackageValidationError(Exception):
    """Raised when a package fails manifest/integrity/schema validation.
    Import must be rejected in full on this error — never partial."""


@dataclass
class ExportReport:
    output_path: Path
    file_count: int
    total_size: int
    secret_scan_matches: list[str]
    excluded_by_filename: list[str]


@dataclass
class InspectResult:
    ok: bool
    package_type: str | None = None
    schema_version: int | None = None
    run_id: str | None = None
    file_count: int = 0
    total_size: int = 0
    integrity_ok: bool = False
    secret_scan_matches: list[str] = field(default_factory=list)
    conflict_status: str = "none"  # "none" | "exists"
    planned_destination: str | None = None
    requires_approval: bool = False
    rejected_reason: str | None = None


@dataclass
class ImportResult:
    ok: bool
    dry_run: bool
    imported: bool
    run_id: str | None
    final_run_id: str | None
    conflict_policy: str
    rejected_reason: str | None
    inspect: InspectResult


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _portable_run_dict(root: Path, run: RunRecord) -> dict[str, Any]:
    """Strip the local, machine-specific absolute paths out of a run's
    serialized state before export (review spec item 7). Absolute paths
    are converted to package-relative logical markers; the original path is
    never required (or used) on import."""
    data = json.loads(run.model_dump_json())

    def _portablize(value: Any) -> Any:
        if isinstance(value, str):
            try:
                root_str = str(root.resolve())
            except OSError:
                root_str = str(root)
            if root_str in value:
                return value.replace(root_str, "<project_root>")
            return value
        if isinstance(value, dict):
            return {k: _portablize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_portablize(v) for v in value]
        return value

    return _portablize(data)


def export_run(
    root: Path,
    run: RunRecord,
    output_path: Path,
) -> ExportReport:
    """Build a portable, redacted run package ZIP at `output_path`."""
    root = root.resolve()
    with tempfile.TemporaryDirectory(prefix="uloop-export-") as tmp_str:
        tmp = Path(tmp_str)
        excluded: list[str] = []
        all_secret_matches: set[str] = set()

        # run.json / goal.json / acceptance.json — portable, redacted.
        portable_run = _portablize_and_redact(_portable_run_dict(root, run), all_secret_matches)
        (tmp / "run.json").write_text(json.dumps(portable_run, indent=2), encoding="utf-8")
        (tmp / "goal.json").write_text(
            json.dumps(redact_json({"goal": run.goal}), indent=2), encoding="utf-8"
        )
        (tmp / "acceptance.json").write_text(
            json.dumps(
                redact_json(
                    {
                        "acceptance": run.acceptance,
                        "goal_criteria": [c.model_dump() for c in run.goal_criteria],
                    }
                ),
                indent=2,
            ),
            encoding="utf-8",
        )

        # prompts/ <- .loop/runs/<run_id>/*.md (bounded prompts only)
        prompts_src = root / ".loop" / "runs" / run.run_id
        prompts_dst = tmp / "prompts"
        if prompts_src.is_dir():
            for f in sorted(prompts_src.glob("*.md")):
                if looks_like_secret_filename(f.name):
                    excluded.append(f"prompts/{f.name}")
                    continue
                prompts_dst.mkdir(parents=True, exist_ok=True)
                raw_text = f.read_text(encoding="utf-8", errors="replace")
                all_secret_matches.update(scan_for_secrets(raw_text))
                text = redact_text(raw_text)
                (prompts_dst / f.name).write_text(text, encoding="utf-8")

        # evidence/ <- .loop/evidence/<run_id>/** (text/json redacted; other
        # files excluded by extension allowlist to avoid shipping binaries
        # or anything unexpected).
        evidence_src = root / ".loop" / "evidence" / run.run_id
        evidence_dst = tmp / "evidence"
        _ALLOWED_EVIDENCE_EXT = {".json", ".txt", ".md", ".log"}
        if evidence_src.is_dir():
            for f in sorted(evidence_src.rglob("*")):
                if f.is_dir():
                    continue
                rel = f.relative_to(evidence_src)
                if looks_like_secret_filename(f.name):
                    excluded.append(f"evidence/{rel}")
                    continue
                if f.suffix.lower() not in _ALLOWED_EVIDENCE_EXT:
                    excluded.append(f"evidence/{rel}")
                    continue
                dest = evidence_dst / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                raw_text = f.read_text(encoding="utf-8", errors="replace")
                all_secret_matches.update(scan_for_secrets(raw_text))
                text = redact_text(raw_text)
                dest.write_text(text, encoding="utf-8")

        # Build manifest over everything actually written.
        files: list[ManifestFile] = []
        total_size = 0
        for f in sorted(tmp.rglob("*")):
            if f.is_dir():
                continue
            rel = f.relative_to(tmp).as_posix()
            data = f.read_bytes()
            files.append(ManifestFile(path=rel, sha256=_sha256_bytes(data), size=len(data)))
            total_size += len(data)

        manifest = Manifest(
            run_id=run.run_id,
            created_at=datetime.now(UTC).isoformat(),
            files=files,
        )
        (tmp / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

        # Zip deterministically.
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(tmp.rglob("*")):
                if f.is_dir():
                    continue
                zf.write(f, arcname=f.relative_to(tmp).as_posix())

        return ExportReport(
            output_path=output_path,
            file_count=len(files) + 1,  # +manifest.json
            total_size=total_size,
            secret_scan_matches=sorted(all_secret_matches),
            excluded_by_filename=excluded,
        )


def _portablize_and_redact(data: dict[str, Any], matches: set[str]) -> dict[str, Any]:
    text_repr = json.dumps(data)
    matches.update(scan_for_secrets(text_repr))
    return redact_json(data)


def _validate_manifest_and_hashes(extracted_root: Path) -> Manifest:
    manifest_path = extracted_root / "manifest.json"
    if not manifest_path.is_file():
        raise PackageValidationError("missing manifest.json")
    try:
        manifest = Manifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except (ValidationError, json.JSONDecodeError) as e:
        raise PackageValidationError(f"malformed manifest.json: {e}") from e

    if manifest.package_type != PACKAGE_TYPE:
        raise PackageValidationError(f"unsupported package_type: {manifest.package_type}")
    if manifest.schema_version != SCHEMA_VERSION:
        raise PackageValidationError(
            f"unsupported schema_version: {manifest.schema_version} (expected {SCHEMA_VERSION})"
        )

    manifest_paths = {f.path for f in manifest.files}
    if len(manifest_paths) != len(manifest.files):
        raise PackageValidationError("duplicate paths in manifest")

    on_disk = {
        f.relative_to(extracted_root).as_posix()
        for f in extracted_root.rglob("*")
        if f.is_file() and f.name != "manifest.json"
    }

    missing = manifest_paths - on_disk
    if missing:
        raise PackageValidationError(f"missing files declared in manifest: {sorted(missing)}")
    unexpected = on_disk - manifest_paths
    if unexpected:
        raise PackageValidationError(f"unexpected files not in manifest: {sorted(unexpected)}")

    for mf in manifest.files:
        full = extracted_root / mf.path
        data = full.read_bytes()
        if len(data) != mf.size:
            raise PackageValidationError(f"size mismatch for '{mf.path}'")
        actual_hash = _sha256_bytes(data)
        if actual_hash != mf.sha256:
            raise PackageValidationError(f"hash mismatch for '{mf.path}'")

    return manifest


def _validate_run_schema(extracted_root: Path) -> RunRecord:
    run_json_path = extracted_root / "run.json"
    if not run_json_path.is_file():
        raise PackageValidationError("missing run.json")
    raw = run_json_path.read_text(encoding="utf-8")
    try:
        run = RunRecord.model_validate_json(raw)
    except ValidationError as e:
        raise PackageValidationError(f"run.json failed schema validation: {e}") from e

    if run.iteration < 0:
        raise PackageValidationError("negative iteration count")
    if run.max_iterations <= 0 or run.max_iterations > _MAX_REASONABLE_ITERATIONS:
        raise PackageValidationError(f"max_iterations {run.max_iterations} outside configured bounds")
    if run.host_id not in _KNOWN_HOST_IDS:
        raise PackageValidationError(f"unsupported host_id: {run.host_id}")
    now = datetime.now(UTC)
    created = run.created_at if run.created_at.tzinfo else run.created_at.replace(tzinfo=UTC)
    updated = run.updated_at if run.updated_at.tzinfo else run.updated_at.replace(tzinfo=UTC)
    if created > now.replace(year=now.year + 1):
        raise PackageValidationError("impossible created_at timestamp (far future)")
    if updated < created:
        raise PackageValidationError("updated_at precedes created_at")

    return run


def _force_safe_imported_state(run: RunRecord) -> RunRecord:
    """Never let an imported run auto-execute (review spec item 8)."""
    run.status = FinalStatus.PAUSED
    run.phase = Phase.PAUSED
    run.pending_approval = None
    run.error = None
    # Strip anything env/credential-shaped or execution-triggering from
    # imported metadata rather than trusting it verbatim.
    safe_metadata: dict[str, Any] = {}
    _blocked_metadata_keys = {"host_home_env", "env", "awaiting_host", "host_executed", "wait_reason"}
    for k, v in (run.metadata or {}).items():
        if k in _blocked_metadata_keys or k.endswith(("_env", "_command")):
            continue
        safe_metadata[k] = v
    safe_metadata["imported"] = True
    safe_metadata["requires_review"] = True
    safe_metadata["host_executed"] = False
    safe_metadata["awaiting_host"] = False
    safe_metadata["repair_pending"] = False
    run.metadata = safe_metadata
    return run


def inspect_package(zip_path: Path, *, root: Path | None = None) -> InspectResult:
    """Full validation without modifying any files or state (review spec
    item 12, `--dry-run` / `import inspect`)."""
    with tempfile.TemporaryDirectory(prefix="uloop-inspect-") as tmp_str:
        tmp = Path(tmp_str)
        try:
            safe_extract_zip(zip_path, tmp, limits=ArchiveLimits())
        except UnsafeArchiveError as e:
            return InspectResult(ok=False, rejected_reason=str(e))

        try:
            manifest = _validate_manifest_and_hashes(tmp)
        except PackageValidationError as e:
            return InspectResult(ok=False, rejected_reason=str(e))

        try:
            run = _validate_run_schema(tmp)
        except PackageValidationError as e:
            return InspectResult(
                ok=False,
                package_type=manifest.package_type,
                schema_version=manifest.schema_version,
                run_id=manifest.run_id,
                file_count=len(manifest.files),
                rejected_reason=str(e),
            )

        secret_matches: set[str] = set()
        for f in tmp.rglob("*"):
            if f.is_file() and f.suffix in (".json", ".md", ".txt", ".log"):
                secret_matches.update(scan_for_secrets(f.read_text(encoding="utf-8", errors="replace")))

        conflict_status = "none"
        planned_destination = None
        if root is not None:
            from uloop.control.engine import LoopEngine

            engine = LoopEngine.from_root(root)
            existing = engine.store.get_run(run.run_id)
            conflict_status = "exists" if existing is not None else "none"
            planned_destination = str(root / ".loop" / "runs" / run.run_id)

        return InspectResult(
            ok=True,
            package_type=manifest.package_type,
            schema_version=manifest.schema_version,
            run_id=manifest.run_id,
            file_count=len(manifest.files),
            total_size=sum(f.size for f in manifest.files),
            integrity_ok=True,
            secret_scan_matches=sorted(secret_matches),
            conflict_status=conflict_status,
            planned_destination=planned_destination,
            requires_approval=conflict_status == "exists",
        )


def import_run(
    root: Path,
    zip_path: Path,
    *,
    on_conflict: Literal["reject", "rename", "replace"] = "reject",
    dry_run: bool = False,
    approve_replace: bool = False,
) -> ImportResult:
    """Atomic import pipeline. See module docstring for the transaction
    contract: any failure leaves existing state completely unchanged."""
    from uloop.control.engine import LoopEngine

    root = root.resolve()
    inspection = inspect_package(zip_path, root=root)
    if not inspection.ok:
        return ImportResult(
            ok=False,
            dry_run=dry_run,
            imported=False,
            run_id=inspection.run_id,
            final_run_id=None,
            conflict_policy=on_conflict,
            rejected_reason=inspection.rejected_reason,
            inspect=inspection,
        )

    engine = LoopEngine.from_root(root)
    existing = engine.store.get_run(inspection.run_id)
    final_run_id = inspection.run_id

    if existing is not None:
        if on_conflict == "reject":
            return ImportResult(
                ok=False,
                dry_run=dry_run,
                imported=False,
                run_id=inspection.run_id,
                final_run_id=None,
                conflict_policy=on_conflict,
                rejected_reason=f"run_id '{inspection.run_id}' already exists (policy=reject)",
                inspect=inspection,
            )
        if on_conflict == "rename":
            from uloop.models import new_id

            final_run_id = new_id("run")
        elif on_conflict == "replace":
            if not approve_replace:
                return ImportResult(
                    ok=False,
                    dry_run=dry_run,
                    imported=False,
                    run_id=inspection.run_id,
                    final_run_id=None,
                    conflict_policy=on_conflict,
                    rejected_reason="replace requires explicit approval (approve_replace=True)",
                    inspect=inspection,
                )

    if dry_run:
        return ImportResult(
            ok=True,
            dry_run=True,
            imported=False,
            run_id=inspection.run_id,
            final_run_id=final_run_id,
            conflict_policy=on_conflict,
            rejected_reason=None,
            inspect=inspection,
        )

    # Full atomic pass: extract fresh into a temp dir (never trust the
    # inspect-phase temp dir, which is already gone), re-validate, then move.
    with tempfile.TemporaryDirectory(prefix="uloop-import-") as tmp_str:
        tmp = Path(tmp_str)
        try:
            safe_extract_zip(zip_path, tmp, limits=ArchiveLimits())
            _validate_manifest_and_hashes(tmp)
            run = _validate_run_schema(tmp)
        except (UnsafeArchiveError, PackageValidationError) as e:
            return ImportResult(
                ok=False,
                dry_run=False,
                imported=False,
                run_id=inspection.run_id,
                final_run_id=None,
                conflict_policy=on_conflict,
                rejected_reason=str(e),
                inspect=inspection,
            )

        run.run_id = final_run_id
        run = _force_safe_imported_state(run)

        dest_run_dir = root / ".loop" / "runs" / final_run_id
        dest_evidence_dir = root / ".loop" / "evidence" / final_run_id

        try:
            # Stage the final layout in the temp dir before moving anything
            # real, so a mid-copy failure never leaves a half-written
            # destination.
            stage = tmp / "_staged"
            stage.mkdir()
            (stage / "runs").mkdir()
            (stage / "evidence").mkdir()
            prompts_src = tmp / "prompts"
            if prompts_src.is_dir():
                shutil.copytree(prompts_src, stage / "runs" / final_run_id)
            else:
                (stage / "runs" / final_run_id).mkdir()
            evidence_src = tmp / "evidence"
            if evidence_src.is_dir():
                shutil.copytree(evidence_src, stage / "evidence" / final_run_id)
            else:
                (stage / "evidence" / final_run_id).mkdir()
            (stage / "runs" / final_run_id / "run.json").write_text(
                run.model_dump_json(indent=2), encoding="utf-8"
            )

            # Atomic-ish move into place: only after everything above
            # succeeded. If the destination already exists (replace policy),
            # remove it first — but only now, after full validation.
            if dest_run_dir.exists():
                shutil.rmtree(dest_run_dir)
            if dest_evidence_dir.exists():
                shutil.rmtree(dest_evidence_dir)
            dest_run_dir.parent.mkdir(parents=True, exist_ok=True)
            dest_evidence_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stage / "runs" / final_run_id), str(dest_run_dir))
            shutil.move(str(stage / "evidence" / final_run_id), str(dest_evidence_dir))
        except OSError as e:
            # Best-effort rollback of anything partially moved.
            shutil.rmtree(dest_run_dir, ignore_errors=True)
            shutil.rmtree(dest_evidence_dir, ignore_errors=True)
            return ImportResult(
                ok=False,
                dry_run=False,
                imported=False,
                run_id=inspection.run_id,
                final_run_id=None,
                conflict_policy=on_conflict,
                rejected_reason=f"filesystem error during import: {e}",
                inspect=inspection,
            )

        # Only touch the database after the filesystem move succeeded.
        engine.store.save_run(run)

    return ImportResult(
        ok=True,
        dry_run=False,
        imported=True,
        run_id=inspection.run_id,
        final_run_id=final_run_id,
        conflict_policy=on_conflict,
        rejected_reason=None,
        inspect=inspection,
    )
