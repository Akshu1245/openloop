from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from uloop.portability.safe_archive import (
    ArchiveLimits,
    UnsafeArchiveError,
    safe_extract_zip,
    sanitize_member_path,
)


def _make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def test_valid_archive_extracts_cleanly(tmp_path: Path):
    zpath = _make_zip(tmp_path / "ok.zip", {"a.txt": b"hello", "sub/b.txt": b"world"})
    dest = tmp_path / "dest"
    report = safe_extract_zip(zpath, dest)
    assert set(report.extracted_files) == {"a.txt", "sub/b.txt"}
    assert (dest / "a.txt").read_bytes() == b"hello"
    assert (dest / "sub" / "b.txt").read_bytes() == b"world"


def test_dotdot_traversal_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil.zip", {"../evil.txt": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)
    assert not (tmp_path / "evil.txt").exists()


def test_nested_dotdot_traversal_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil2.zip", {"sub/../../evil.txt": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)


def test_backslash_traversal_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil3.zip", {"..\\evil.txt": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)


def test_absolute_unix_path_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil4.zip", {"/etc/passwd": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)


def test_windows_drive_path_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil5.zip", {"C:/Windows/System32/evil.dll": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)


def test_unc_path_rejected(tmp_path: Path):
    zpath = _make_zip(tmp_path / "evil6.zip", {"//server/share/evil.txt": b"pwned"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)


def test_nul_byte_in_path_rejected():
    with pytest.raises(UnsafeArchiveError):
        sanitize_member_path("a\x00b", max_path_length=240, max_depth=20)


def test_empty_path_rejected():
    with pytest.raises(UnsafeArchiveError):
        sanitize_member_path("", max_path_length=240, max_depth=20)


def test_ambiguous_normalized_path_rejected():
    with pytest.raises(UnsafeArchiveError):
        sanitize_member_path("././.", max_path_length=240, max_depth=20)


def test_symlink_entry_rejected(tmp_path: Path):
    zpath = tmp_path / "evil_symlink.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        # Set Unix mode bits for a symlink (S_IFLNK) in the upper 16 bits.
        info.external_attr = (0o120777 & 0xFFFF) << 16
        zf.writestr(info, "/etc/passwd")
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="symlink"):
        safe_extract_zip(zpath, dest)


def test_write_through_symlinked_directory_rejected(tmp_path: Path):
    """Even if a symlink entry somehow got past the first check (defense in
    depth), writing through an already-symlinked directory must be refused."""
    dest = tmp_path / "dest"
    dest.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (dest / "linked").symlink_to(outside)
    zpath = _make_zip(tmp_path / "z.zip", {"linked/evil.txt": b"pwned"})
    with pytest.raises(UnsafeArchiveError, match="symlink"):
        safe_extract_zip(zpath, dest)
    assert not (outside / "evil.txt").exists()


def test_duplicate_normalized_paths_rejected(tmp_path: Path):
    zpath = tmp_path / "dup.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("a/b.txt", "1")
        zf.writestr("a/./b.txt", "2")  # normalizes to the same path as above
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="duplicate"):
        safe_extract_zip(zpath, dest)


def test_zip_bomb_compression_ratio_rejected(tmp_path: Path):
    zpath = tmp_path / "bomb.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        # Highly compressible data => huge compression ratio.
        zf.writestr("bomb.txt", b"0" * (10 * 1024 * 1024))
    dest = tmp_path / "dest"
    limits = ArchiveLimits(max_compression_ratio=50.0, max_file_size=100 * 1024 * 1024)
    with pytest.raises(UnsafeArchiveError, match="compression ratio"):
        safe_extract_zip(zpath, dest, limits=limits)


def test_excessive_file_count_rejected(tmp_path: Path):
    zpath = tmp_path / "many.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for i in range(20):
            zf.writestr(f"f{i}.txt", "x")
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="file count"):
        safe_extract_zip(zpath, dest, limits=ArchiveLimits(max_files=10))


def test_oversized_individual_file_rejected(tmp_path: Path):
    zpath = tmp_path / "big.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("big.txt", b"x" * 1000)
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="size"):
        safe_extract_zip(zpath, dest, limits=ArchiveLimits(max_file_size=100))


def test_path_length_limit_rejected(tmp_path: Path):
    long_name = "a" * 500 + ".txt"
    zpath = _make_zip(tmp_path / "longpath.zip", {long_name: b"x"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="length"):
        safe_extract_zip(zpath, dest, limits=ArchiveLimits(max_path_length=100))


def test_directory_depth_limit_rejected(tmp_path: Path):
    deep_path = "/".join(["d"] * 30) + "/f.txt"
    zpath = _make_zip(tmp_path / "deep.zip", {deep_path: b"x"})
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="depth"):
        safe_extract_zip(zpath, dest, limits=ArchiveLimits(max_depth=5))


def test_corrupted_zip_rejected(tmp_path: Path):
    bad = tmp_path / "corrupt.zip"
    bad.write_bytes(b"this is not a zip file at all")
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError, match="corrupted|invalid"):
        safe_extract_zip(bad, dest)


def test_paths_with_spaces_extract_correctly(tmp_path: Path):
    zpath = _make_zip(tmp_path / "spaces.zip", {"a folder/a file.txt": b"content"})
    dest = tmp_path / "dest"
    report = safe_extract_zip(zpath, dest)
    assert "a folder/a file.txt" in report.extracted_files
    assert (dest / "a folder" / "a file.txt").read_bytes() == b"content"


def test_unicode_filenames_extract_correctly(tmp_path: Path):
    zpath = _make_zip(tmp_path / "unicode.zip", {"résumé/日本語.txt": b"content"})
    dest = tmp_path / "dest"
    report = safe_extract_zip(zpath, dest)
    assert "résumé/日本語.txt" in report.extracted_files
    assert (dest / "résumé" / "日本語.txt").read_bytes() == b"content"


def test_no_partial_extraction_on_rejection(tmp_path: Path):
    """A single bad entry among otherwise-valid entries must reject the
    whole archive, not extract the good ones and skip the bad one."""
    zpath = tmp_path / "mixed.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("good.txt", "fine")
        zf.writestr("../evil.txt", "pwned")
    dest = tmp_path / "dest"
    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zpath, dest)
    assert not (dest / "good.txt").exists()
