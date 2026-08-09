#!/usr/bin/env python3
"""
Build a clean, production-oriented release ZIP of OpenLoop.

Uses an explicit denylist rather than "git ls-files" because this project
is not guaranteed to be inside a git working tree when packaged (e.g. after
extraction from a review ZIP with no .git directory). If a .git directory
IS present, this script cross-checks against `git status --porcelain` to
warn about untracked files that are about to be included, but it does not
require git to run at all.

Usage:
    python scripts/make_release_zip.py [output.zip]

Excludes, unconditionally:
    - .loop/                (all runtime state: state.db, worktrees, runs,
                              evidence, logs, decisions, failures)
    - __pycache__/, *.pyc, *.pyo
    - .pytest_cache/, .ruff_cache/, .mypy_cache/
    - *.egg-info/
    - .venv/, venv/, env/, node_modules/
    - .env, .env.*
    - dist/, build/
    - any file whose name looks like a credential/token/secret store
    - any leftover pytest tmp dirs (.tmp-*, .pytest-tmp*) from local test runs
    - .git/ itself (source control metadata, not a deliverable)

This is deliberately conservative: when in doubt, a path is excluded rather
than included, because the failure mode of a broken release is "user has to
regenerate a folder" while the failure mode of an unclean release is
"secrets or run history leak."
"""

from __future__ import annotations

import fnmatch
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Directory names excluded anywhere in the tree.
EXCLUDED_DIR_NAMES = {
    ".loop",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "dist",
    "build",
}

# Glob patterns excluded anywhere in the tree (matched against the filename).
EXCLUDED_FILE_GLOBS = (
    "*.pyc",
    "*.pyo",
    "*.egg-info",
    ".env",
    ".env.*",
    "*.tmp-test*",
    "credentials*",
    "*token*",
    "*.secret",
    "*.pem",
    "*.key",
)

# Top-level directory names (relative to REPO_ROOT) excluded outright.
# These are leftovers from local pytest runs and should never ship.
EXCLUDED_TOP_LEVEL_PREFIXES = (
    ".tmp-pytest",
    ".pytest-tmp",
    ".tmp-test",
)


def _is_excluded(path: Path) -> bool:
    rel_parts = path.relative_to(REPO_ROOT).parts
    if not rel_parts:
        return False
    top = rel_parts[0]
    for prefix in EXCLUDED_TOP_LEVEL_PREFIXES:
        if top.startswith(prefix):
            return True
    for part in rel_parts[:-1] if path.is_file() else rel_parts:
        if part in EXCLUDED_DIR_NAMES or part.endswith(".egg-info"):
            return True
    name = path.name
    for glob in EXCLUDED_FILE_GLOBS:
        if fnmatch.fnmatch(name, glob):
            return True
    return False


def _iter_files() -> list[Path]:
    files: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if path.is_dir():
            continue
        if _is_excluded(path):
            continue
        files.append(path)
    return files


def _warn_untracked_git(included: list[Path]) -> None:
    """Best-effort git cross-check. Never fatal, never required."""
    git_dir = REPO_ROOT / ".git"
    if not git_dir.is_dir():
        print("[make_release_zip] No .git directory found; skipping git cross-check.")
        return
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--ignored"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[make_release_zip] git status check skipped: {exc}")
        return
    if out.returncode != 0:
        return
    ignored = {
        line[3:].strip()
        for line in out.stdout.splitlines()
        if line.startswith("!! ")
    }
    hits = [
        p
        for p in included
        if str(p.relative_to(REPO_ROOT)).replace("\\", "/") in ignored
    ]
    if hits:
        print(f"[make_release_zip] WARNING: {len(hits)} included file(s) are git-ignored:")
        for p in hits[:20]:
            print(f"    {p.relative_to(REPO_ROOT)}")
        if len(hits) > 20:
            print(f"    ... and {len(hits) - 20} more")


def build_zip(output_path: Path) -> None:
    files = sorted(_iter_files())
    _warn_untracked_git(files)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arcname = path.relative_to(REPO_ROOT)
            zf.write(path, arcname=str(arcname))
    print(f"[make_release_zip] Wrote {len(files)} files to {output_path}")


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "dist" / "openloop-release.zip"
    build_zip(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
