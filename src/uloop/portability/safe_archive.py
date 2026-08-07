"""
Safe extraction of untrusted ZIP archives.

Never uses `ZipFile.extractall()` on untrusted input. Every entry's path is
sanitized and validated *before* any file is written, and every write is
followed by a containment check against the resolved extraction root.

Threat model covered (see review spec, export/import hardening):
  - "../" and "..\\" traversal
  - absolute Unix paths
  - Windows drive-qualified paths (C:\\...)
  - UNC paths (\\\\server\\share\\...)
  - NUL bytes / invalid path encodings
  - empty or ambiguous normalized paths
  - symlink entries (rejected outright)
  - ZIP bombs / resource exhaustion (compressed size, uncompressed size,
    per-file size, file count, path length, compression ratio)

Windows junctions/reparse points cannot be created or tested on this
(Linux) environment. The containment-check-after-write guard defends
against them in principle (a junction that redirects a write would still
be caught by resolving the final path and checking it's under the
extraction root), but this specific scenario is NOT integration-tested
here. See test_run_package_security.py for the explicit marker.
"""

from __future__ import annotations

import os
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath


class UnsafeArchiveError(Exception):
    """Raised when an archive fails validation. The archive must be
    rejected in full — never partially extracted."""


@dataclass
class ArchiveLimits:
    max_files: int = 2000
    max_total_uncompressed: int = 200 * 1024 * 1024  # 200 MB
    max_file_size: int = 50 * 1024 * 1024  # 50 MB per file
    max_compressed_size: int = 100 * 1024 * 1024  # 100 MB archive itself
    max_compression_ratio: float = 200.0  # uncompressed/compressed per file
    max_path_length: int = 240
    max_depth: int = 20


@dataclass
class ExtractionReport:
    extracted_files: list[str] = field(default_factory=list)
    rejected_entries: list[str] = field(default_factory=list)
    total_uncompressed: int = 0


def _reject(reason: str, entry: str, rejected: list[str]) -> None:
    rejected.append(f"{entry}: {reason}")
    raise UnsafeArchiveError(f"Unsafe archive entry '{entry}': {reason}")


def sanitize_member_path(raw_path: str, *, max_path_length: int, max_depth: int) -> str:
    """
    Validate and normalize a single archive member path. Returns a
    POSIX-style relative path safe to join under an extraction root.
    Raises UnsafeArchiveError on anything suspicious. Fails closed: an
    ambiguous or unrecognized path shape is rejected rather than guessed at.
    """
    if raw_path is None or raw_path == "":
        raise UnsafeArchiveError("empty path")
    if "\x00" in raw_path:
        raise UnsafeArchiveError("NUL byte in path")
    try:
        raw_path.encode("utf-8")
    except UnicodeEncodeError as e:
        raise UnsafeArchiveError(f"invalid path encoding: {e}") from e

    # Reject backslash traversal / Windows-style paths outright — a ZIP
    # entry should always use forward slashes per the ZIP spec; a backslash
    # is either a literal filename character (rare, and we reject it to be
    # safe) or an attempt to smuggle a Windows-style path.
    if "\\" in raw_path:
        raise UnsafeArchiveError("backslash in path (possible Windows-style traversal)")

    # Reject Windows drive-qualified paths and UNC paths even without
    # backslashes (e.g. "C:/Windows/System32/evil.dll" or "//server/share").
    if PureWindowsPath(raw_path).drive:
        raise UnsafeArchiveError("Windows drive-qualified path")
    # (Leading backslashes are already caught by the backslash check above;
    # this covers the forward-slash UNC-style form.)
    if raw_path.startswith("//"):
        raise UnsafeArchiveError("UNC-style path")

    # Reject absolute Unix paths.
    if raw_path.startswith("/"):
        raise UnsafeArchiveError("absolute path")

    # Windows device paths (\\.\ , \\?\ ) are already covered by the
    # backslash rejection above — they cannot reach this point.

    parts = [p for p in raw_path.split("/") if p not in ("", ".")]
    if not parts:
        raise UnsafeArchiveError("empty or ambiguous normalized path")
    if ".." in parts:
        raise UnsafeArchiveError("'..' path traversal component")
    if len(parts) > max_depth:
        raise UnsafeArchiveError(f"path depth {len(parts)} exceeds limit {max_depth}")

    normalized = "/".join(parts)
    if len(normalized) > max_path_length:
        raise UnsafeArchiveError(f"path length {len(normalized)} exceeds limit {max_path_length}")

    return normalized


def _is_symlink_entry(info: zipfile.ZipInfo) -> bool:
    """Detect a symlink entry via the Unix mode bits stored in the upper
    16 bits of external_attr (standard zipfile convention on POSIX-created
    archives). Archives created on Windows won't set this, but also can't
    represent a real symlink in the same way — the containment check after
    write is the backstop either way."""
    unix_mode = info.external_attr >> 16
    return stat.S_ISLNK(unix_mode) if unix_mode else False


def safe_extract_zip(
    zip_path: Path,
    dest_root: Path,
    *,
    limits: ArchiveLimits | None = None,
) -> ExtractionReport:
    """
    Validate and extract `zip_path` into `dest_root`. Raises
    UnsafeArchiveError and extracts NOTHING if any entry or aggregate limit
    fails validation — this function either fully succeeds or leaves
    dest_root untouched (callers should extract into a fresh temp directory
    per the atomic-import design, so "untouched" here means no partial
    writes into that fresh directory).
    """
    limits = limits or ArchiveLimits()
    dest_root = dest_root.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    if not zip_path.is_file():
        raise UnsafeArchiveError(f"archive not found: {zip_path}")
    if zip_path.stat().st_size > limits.max_compressed_size:
        raise UnsafeArchiveError(
            f"archive compressed size {zip_path.stat().st_size} exceeds limit {limits.max_compressed_size}"
        )

    report = ExtractionReport()

    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise UnsafeArchiveError(f"corrupted or invalid ZIP file: {e}") from e

    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_files:
            raise UnsafeArchiveError(f"file count {len(infos)} exceeds limit {limits.max_files}")

        # Pass 1: validate everything before writing anything.
        planned: list[tuple[zipfile.ZipInfo, str, Path]] = []
        seen_normalized: set[str] = set()
        total_uncompressed = 0
        for info in infos:
            raw = info.filename
            is_dir = raw.endswith("/")
            try:
                normalized = sanitize_member_path(
                    raw, max_path_length=limits.max_path_length, max_depth=limits.max_depth
                )
            except UnsafeArchiveError as e:
                report.rejected_entries.append(f"{raw}: {e}")
                raise

            if normalized in seen_normalized:
                raise UnsafeArchiveError(f"duplicate normalized path: {normalized}")
            seen_normalized.add(normalized)

            if _is_symlink_entry(info):
                raise UnsafeArchiveError(f"symlink entry rejected: {raw}")

            if not is_dir:
                if info.file_size > limits.max_file_size:
                    raise UnsafeArchiveError(
                        f"file '{normalized}' size {info.file_size} exceeds limit {limits.max_file_size}"
                    )
                if info.compress_size > 0:
                    ratio = info.file_size / max(info.compress_size, 1)
                    if ratio > limits.max_compression_ratio:
                        raise UnsafeArchiveError(
                            f"file '{normalized}' compression ratio {ratio:.1f} exceeds limit "
                            f"{limits.max_compression_ratio} (possible zip bomb)"
                        )
                total_uncompressed += info.file_size

            target = dest_root / normalized
            # Containment check on the *planned* path before any write.
            resolved_target = Path(os.path.normpath(str(target)))
            if not str(resolved_target).startswith(str(dest_root) + os.sep) and resolved_target != dest_root:
                raise UnsafeArchiveError(f"path '{normalized}' escapes extraction root")

            planned.append((info, normalized, target))

        if total_uncompressed > limits.max_total_uncompressed:
            raise UnsafeArchiveError(
                f"total uncompressed size {total_uncompressed} exceeds limit {limits.max_total_uncompressed}"
            )
        report.total_uncompressed = total_uncompressed

        # Pass 2: extract one entry at a time, never via extractall().
        for info, normalized, target in planned:
            is_dir = info.filename.endswith("/")
            # Verify every parent directory is a real directory we created
            # (not a symlink planted by an earlier, already-rejected entry —
            # defense in depth even though pass 1 already rejects symlink
            # entries outright).
            parent = target.parent
            parent.mkdir(parents=True, exist_ok=True)
            for ancestor in [parent, *parent.parents]:
                if ancestor == dest_root:
                    break
                if ancestor.is_symlink():
                    raise UnsafeArchiveError(f"refusing to write through symlinked directory: {ancestor}")

            if is_dir:
                target.mkdir(parents=True, exist_ok=True)
                continue

            with zf.open(info) as src, open(target, "wb") as dst:
                remaining = info.file_size
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)

            # Final containment check on the actual resolved path after write.
            if target.is_symlink() or not is_within_root(target, dest_root):
                target.unlink(missing_ok=True)
                raise UnsafeArchiveError(f"post-write containment check failed for '{normalized}'")

            report.extracted_files.append(normalized)

    return report


def is_within_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False
