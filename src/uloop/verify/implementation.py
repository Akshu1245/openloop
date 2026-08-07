"""Classify git changes into implementation vs administrative files."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

from uloop.verify.git_evidence import collect_diff

# Paths that never count as product/implementation evidence.
_ADMIN_PREFIXES = (
    ".loop/",
    ".loop\\",
    ".design-intelligence/",
    ".design-intelligence\\",
    "reports/",
    "reports\\",
    ".git/",
    ".git\\",
)

_ADMIN_NAMES = {
    "DESIGN.md",
    ".loop-write-lock",
    "HOST_DONE.json",
    "HOST_STATUS.json",
    "NEXT_PROMPT.md",
    "REPORT.md",
    "REPORT.json",
    "STATE.md",
}


def normalize_repo_path(path: str) -> str:
    p = path.strip().replace("\\", "/")
    # git status may prefix rename arrows or quotes
    if " -> " in p:
        p = p.split(" -> ", 1)[1]
    p = p.strip().strip('"')
    while p.startswith("./"):
        p = p[2:]
    return p


def is_administrative_path(path: str) -> bool:
    rel = normalize_repo_path(path)
    if not rel:
        return True
    name = PurePosixPath(rel).name
    if name in _ADMIN_NAMES:
        return True
    lowered = rel.lower()
    if any(lowered.startswith(pref.replace("\\", "/").lower()) for pref in _ADMIN_PREFIXES):
        return True
    # evidence / report dumps under common folders
    return "/evidence/" in f"/{lowered}/" or lowered.endswith(".loop")


def classify_changed_files(changed_files: list[str] | None) -> dict[str, Any]:
    files = [normalize_repo_path(f) for f in (changed_files or []) if f and str(f).strip()]
    implementation_files: list[str] = []
    administrative_files: list[str] = []
    for f in files:
        if is_administrative_path(f):
            administrative_files.append(f)
        else:
            implementation_files.append(f)
    return {
        "implementation_changed": bool(implementation_files),
        "implementation_files": implementation_files,
        "administrative_files": administrative_files,
        "changed_files": files,
    }


def collect_implementation_evidence(worktree: Path) -> dict[str, Any]:
    diff = collect_diff(worktree)
    classified = classify_changed_files(list(diff.get("changed_files") or []))
    classified["changed_file_count"] = int(diff.get("changed_file_count") or len(classified["changed_files"]))
    classified["changed_lines"] = int(diff.get("changed_lines") or 0)
    return classified


def path_affected(implementation_files: list[str], target_path: str) -> bool:
    target = normalize_repo_path(target_path).rstrip("/")
    if not target:
        return False
    for f in implementation_files:
        nf = normalize_repo_path(f)
        if nf == target or nf.startswith(target + "/"):
            return True
    return False
