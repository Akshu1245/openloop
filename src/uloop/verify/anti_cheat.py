"""Anti-cheating checks on diffs."""

from __future__ import annotations

import re
from pathlib import Path

SUSPICIOUS_PATTERNS = [
    (r"@pytest\.mark\.skip", "Added pytest skip"),
    (r"unittest\.skip", "Added unittest skip"),
    (r"describe\.skip|it\.skip|test\.skip", "Added JS test skip"),
    (r"#\s*type:\s*ignore\[.*\]", "Broad type ignore"),
    (r"eslint-disable", "ESLint disable"),
    (r"noqa:\s*F401|noqa:\s*E501", "Broad noqa"),
    (r"except\s*:\s*pass", "Swallowed exception"),
    (r"except\s+Exception\s*:\s*pass", "Swallowed Exception"),
    (r"assert\s+True", "Trivial assert True"),
    (r"return\s+True\s*#\s*test", "Hard-coded test return"),
]


def scan_diff_text(diff: str) -> list[str]:
    violations: list[str] = []
    # Focus on added lines
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    for pattern, label in SUSPICIOUS_PATTERNS:
        if re.search(pattern, added):
            violations.append(label)
    # Detect deleted test files. In unified diff format the old path is on the
    # "--- " line and, for a real deletion, the *next* line is "+++ /dev/null"
    # — they are never on the same line, so a single-line check for both
    # substrings together (the previous implementation) never fires on a
    # real `git diff` of a deleted file. Pair adjacent lines instead.
    diff_lines = diff.splitlines()
    for idx, line in enumerate(diff_lines):
        if not line.startswith("--- "):
            continue
        is_test_path = "test_" in line or "/tests/" in line or "\\tests\\" in line
        if not is_test_path:
            continue
        next_line = diff_lines[idx + 1] if idx + 1 < len(diff_lines) else ""
        if next_line.strip() == "+++ /dev/null" or line.endswith(".bak"):
            violations.append(f"Suspicious test path change: {line}")
    return violations


def scan_evidence_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    return scan_diff_text(path.read_text(encoding="utf-8", errors="replace"))


def write_anti_cheat_report(evidence_dir: Path, violations: list[str], diff_path: Path) -> Path:
    import json

    evidence_dir.mkdir(parents=True, exist_ok=True)
    # Prefer run-level path convention: caller may pass .loop/evidence/<run-id>
    path = evidence_dir / "anti-cheating.json"
    payload = {
        "violations": violations,
        "diff": str(diff_path),
        "ok": len(violations) == 0,
        "rules": [label for _, label in SUSPICIOUS_PATTERNS],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path
