"""Git diff evidence collection."""

from __future__ import annotations

import subprocess
from pathlib import Path


def _run(cmd: list[str], cwd: Path) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def collect_diff(worktree: Path) -> dict:
    files: list[str] = []
    code, out = _run(["git", "status", "--porcelain"], worktree)
    if code == 0:
        for line in out.splitlines():
            if len(line) > 3:
                files.append(line[3:].strip())
    _code, diff = _run(["git", "diff", "--stat"], worktree)
    _code2, numstat = _run(["git", "diff", "--numstat"], worktree)
    added = deleted = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            added += int(parts[0])
            deleted += int(parts[1])
    return {
        "changed_files": files,
        "changed_file_count": len(files),
        "changed_lines": added + deleted,
        "diff_stat": diff,
    }


def collect_unified_diff(worktree: Path, *, max_chars: int = 2_000_000) -> str:
    """Full unified diff (tracked changes plus intent-to-add), bounded in size.

    `git diff` alone omits untracked files, which is exactly where an agent's
    new code lives; `--intent-to-add` on a dry-run add would mutate the index,
    so untracked files are appended as synthetic create hunks instead.
    """
    _code, tracked = _run(["git", "diff"], worktree)
    parts = [tracked or ""]
    code, untracked = _run(["git", "ls-files", "--others", "--exclude-standard"], worktree)
    if code == 0:
        for rel in untracked.splitlines():
            rel = rel.strip()
            if not rel:
                continue
            target = worktree / rel
            try:
                if not target.is_file() or target.stat().st_size > 400_000:
                    continue
                body = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            parts.append(f"diff --git a/{rel} b/{rel}\n--- /dev/null\n+++ b/{rel}")
            parts.extend("+" + line for line in body.splitlines())
    return "\n".join(parts)[:max_chars]


def write_diff_evidence(worktree: Path, evidence_dir: Path) -> Path:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    data = collect_diff(worktree)
    path = evidence_dir / "git_diff.txt"
    _code, full = _run(["git", "diff"], worktree)
    path.write_text(full or data.get("diff_stat", ""), encoding="utf-8")
    (evidence_dir / "git_summary.json").write_text(
        __import__("json").dumps(data, indent=2), encoding="utf-8"
    )
    return path
