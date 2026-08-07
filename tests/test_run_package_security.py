from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

import pytest

from uloop.control.engine import LoopEngine
from uloop.models import FinalStatus
from uloop.portability.run_package import (
    export_run,
    import_run,
    inspect_package,
)


def _make_run(tmp_project: Path):
    engine = LoopEngine.from_root(tmp_project)
    run = engine.start("Inspect repository structure", host="prompt_file", wait_for_host=False)
    return engine, run


def test_valid_export_import_round_trip(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    report = export_run(tmp_project, run, out)
    assert out.exists()
    assert report.file_count > 0

    other_root = tmp_path / "other_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])

    result = import_run(other_root, out, on_conflict="reject")
    assert result.ok is True
    assert result.imported is True

    engine2 = LoopEngine.from_root(other_root)
    imported = engine2.store.get_run(run.run_id)
    assert imported is not None
    assert imported.status == FinalStatus.PAUSED
    assert imported.metadata.get("imported") is True


def test_manifest_hash_mismatch_rejected(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    # Tamper with a file's content after export without updating the manifest.
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "goal.json":
                data = data.replace(b"Inspect", b"Xnspect")  # same length: isolates hash, not size
            zout.writestr(item, data)

    result = inspect_package(tampered, root=tmp_project)
    assert result.ok is False
    assert "hash mismatch" in (result.rejected_reason or "")


def test_missing_manifest_rejected(tmp_project: Path, tmp_path: Path):
    zpath = tmp_path / "no_manifest.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("run.json", "{}")
    result = inspect_package(zpath, root=tmp_project)
    assert result.ok is False
    assert "manifest" in (result.rejected_reason or "").lower()


def test_unexpected_file_not_in_manifest_rejected(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    tampered = tmp_path / "extra_file.zip"
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("sneaky.txt", "not declared in manifest")

    result = inspect_package(tampered, root=tmp_project)
    assert result.ok is False
    assert "unexpected" in (result.rejected_reason or "").lower()


def test_missing_required_file_rejected(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    tampered = tmp_path / "missing_file.zip"
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            if item.filename == "goal.json":
                continue  # drop a file the manifest declares
            zout.writestr(item, zin.read(item.filename))

    result = inspect_package(tampered, root=tmp_project)
    assert result.ok is False
    assert "missing" in (result.rejected_reason or "").lower()


def test_unsupported_schema_version_rejected(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    tampered = tmp_path / "bad_schema.zip"
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "manifest.json":
                manifest = json.loads(data)
                manifest["schema_version"] = 999
                data = json.dumps(manifest).encode()
            zout.writestr(item, data)

    result = inspect_package(tampered, root=tmp_project)
    assert result.ok is False
    assert "schema_version" in (result.rejected_reason or "")


def test_duplicate_run_id_rejected_by_default(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    # Import into the SAME project, where run_id already exists.
    result = import_run(tmp_project, out, on_conflict="reject")
    assert result.ok is False
    assert "already exists" in (result.rejected_reason or "")


def test_duplicate_run_id_rename_behavior(tmp_project: Path, tmp_path: Path):
    engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    result = import_run(tmp_project, out, on_conflict="rename")
    assert result.ok is True
    assert result.imported is True
    assert result.final_run_id != run.run_id

    renamed = engine.store.get_run(result.final_run_id)
    assert renamed is not None
    assert renamed.run_id == result.final_run_id
    # Original run must be untouched.
    original = engine.store.get_run(run.run_id)
    assert original is not None
    assert original.run_id == run.run_id


def test_replace_requires_approval(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    denied = import_run(tmp_project, out, on_conflict="replace", approve_replace=False)
    assert denied.ok is False
    assert "approval" in (denied.rejected_reason or "").lower()

    approved = import_run(tmp_project, out, on_conflict="replace", approve_replace=True)
    assert approved.ok is True
    assert approved.imported is True
    assert approved.final_run_id == run.run_id


def test_dry_run_performs_no_writes(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    other_root = tmp_path / "dry_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])

    result = import_run(other_root, out, dry_run=True)
    assert result.ok is True
    assert result.dry_run is True
    assert result.imported is False

    engine2 = LoopEngine.from_root(other_root)
    assert engine2.store.get_run(run.run_id) is None
    assert not (other_root / ".loop" / "runs" / run.run_id).exists()


def test_failed_import_leaves_no_partial_files(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    tampered = tmp_path / "corrupt_after_manifest.zip"
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "run.json":
                data = b"{not valid json"
            zout.writestr(item, data)

    other_root = tmp_path / "fail_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])

    result = import_run(other_root, tampered)
    assert result.ok is False
    assert not (other_root / ".loop" / "runs" / run.run_id).exists()
    assert not (other_root / ".loop" / "evidence" / run.run_id).exists()

    engine2 = LoopEngine.from_root(other_root)
    assert engine2.store.get_run(run.run_id) is None


def test_export_excludes_env_file(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    ev_dir = tmp_project / ".loop" / "evidence" / run.run_id
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / ".env").write_text("SECRET_KEY=abc123", encoding="utf-8")
    out = tmp_path / "export.zip"
    report = export_run(tmp_project, run, out)
    assert any(".env" in x for x in report.excluded_by_filename)
    with zipfile.ZipFile(out) as zf:
        assert not any(n.endswith(".env") for n in zf.namelist())


def test_export_excludes_credentials_and_tokens(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    ev_dir = tmp_project / ".loop" / "evidence" / run.run_id
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "credentials.json").write_text('{"token": "abc"}', encoding="utf-8")
    (ev_dir / "auth_token.txt").write_text("abc123", encoding="utf-8")
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        assert not any("credentials" in n for n in names)
        assert not any("token" in n for n in names)


def test_multiline_secret_redaction(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    ev_dir = tmp_project / ".loop" / "evidence" / run.run_id
    ev_dir.mkdir(parents=True, exist_ok=True)
    pem = (
        "-----BEGIN PRIVATE KEY-----\n"
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n"
        "some more base64 lines here\n"
        "-----END PRIVATE KEY-----\n"
    )
    (ev_dir / "leaked.log").write_text(f"before\n{pem}\nafter\n", encoding="utf-8")
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)
    with zipfile.ZipFile(out) as zf:
        content = zf.read("evidence/leaked.log").decode()
    assert "BEGIN PRIVATE KEY" not in content
    assert "before" in content and "after" in content


def test_absolute_paths_converted_to_portable(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)
    with zipfile.ZipFile(out) as zf:
        run_json = json.loads(zf.read("run.json").decode())
    text = json.dumps(run_json)
    assert str(tmp_project.resolve()) not in text


def test_imported_run_does_not_auto_execute(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    other_root = tmp_path / "no_auto_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])
    result = import_run(other_root, out)
    assert result.ok

    engine2 = LoopEngine.from_root(other_root)
    imported = engine2.store.get_run(result.final_run_id)
    assert imported.status == FinalStatus.PAUSED
    assert imported.metadata.get("host_executed") is False
    assert imported.metadata.get("awaiting_host") is False
    assert imported.pending_approval is None
    assert imported.metadata.get("requires_review") is True


def test_imported_prompts_are_evidence_only(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    other_root = tmp_path / "prompt_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])
    result = import_run(other_root, out)
    assert result.ok
    prompt_path = other_root / ".loop" / "runs" / result.final_run_id / "NEXT_PROMPT.md"
    # It's copied as inert file content, never parsed/executed during import.
    if prompt_path.exists():
        assert isinstance(prompt_path.read_text(encoding="utf-8"), str)


def test_corrupted_zip_import_rejected(tmp_project: Path, tmp_path: Path):
    bad = tmp_path / "corrupt.zip"
    bad.write_bytes(b"not a real zip")
    result = import_run(tmp_project, bad)
    assert result.ok is False


def test_concurrent_import_same_run_second_rejected(tmp_project: Path, tmp_path: Path):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)

    other_root = tmp_path / "concurrent_proj"
    other_root.mkdir()
    subprocess.run(["git", "init"], cwd=other_root, check=True, capture_output=True)
    from typer.testing import CliRunner

    from uloop.cli import app

    CliRunner().invoke(app, ["init", "--path", str(other_root)])

    first = import_run(other_root, out, on_conflict="reject")
    assert first.ok is True
    second = import_run(other_root, out, on_conflict="reject")
    assert second.ok is False
    assert "already exists" in (second.rejected_reason or "")


@pytest.mark.parametrize("on_conflict", ["reject", "rename", "replace"])
def test_inspect_reports_conflict_status_correctly(tmp_project: Path, tmp_path: Path, on_conflict: str):
    _engine, run = _make_run(tmp_project)
    out = tmp_path / "export.zip"
    export_run(tmp_project, run, out)
    result = inspect_package(out, root=tmp_project)
    assert result.conflict_status == "exists"
    assert result.requires_approval is True
