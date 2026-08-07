"""Diff analysis behind the simplicity and surgical-change gates.

Every function here is pure over unified-diff text, so the same diff always
produces the same findings — the gates are evidence, not a second opinion from
a model.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

_HUNK_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
_OLD_FILE_RE = re.compile(r"^--- a/(.+)$")
_COMMENT_RE = re.compile(r"^\s*(#|//|/\*|\*|--|\"\"\"|''')")
_SPECULATIVE_PATTERNS = (
    (r"\bfor (?:the )?future use\b", "speculative 'for future use' code"),
    (r"\bwill be needed\b", "speculative 'will be needed' code"),
    (r"\bnot used yet\b", "unused-on-purpose code"),
    (r"\bplaceholder for\b", "placeholder scaffolding"),
    (r"\bTODO\b.*\b(later|someday|eventually)\b", "deferred TODO scaffolding"),
    (r"\bjust in case\b", "defensive 'just in case' branch"),
)
_ABSTRACTION_RE = re.compile(
    r"^\s*(?:class\s+\w+|(?:abstract\s+)?interface\s+\w+|type\s+\w+\s*=|def\s+\w*factory\w*|class\s+\w*(?:Manager|Factory|Provider|Adapter|Wrapper|Base)\b)"
)


@dataclass
class FileDelta:
    path: str
    added: int = 0
    removed: int = 0
    created: bool = False
    deleted: bool = False
    added_lines: list[str] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)

    @property
    def net(self) -> int:
        return self.added - self.removed

    @property
    def formatting_only(self) -> bool:
        """Churn where the added and removed text is identical once whitespace is dropped."""
        if not self.added_lines or not self.removed_lines:
            return False

        def norm(lines: list[str]) -> str:
            return "".join("".join(line.split()) for line in lines)

        return norm(self.added_lines) == norm(self.removed_lines)


@dataclass
class DiffStats:
    files: list[FileDelta] = field(default_factory=list)

    @property
    def added(self) -> int:
        return sum(f.added for f in self.files)

    @property
    def removed(self) -> int:
        return sum(f.removed for f in self.files)

    @property
    def net(self) -> int:
        return self.added - self.removed

    @property
    def paths(self) -> list[str]:
        return [f.path for f in self.files]

    def by_path(self, path: str) -> FileDelta | None:
        for delta in self.files:
            if delta.path == path:
                return delta
        return None


def parse_diff(diff: str) -> DiffStats:
    """Parse a `git diff` into per-file deltas."""
    stats = DiffStats()
    current: FileDelta | None = None
    pending_old: str | None = None
    for line in diff.splitlines():
        old_match = _OLD_FILE_RE.match(line)
        if old_match:
            pending_old = old_match.group(1)
            continue
        if line.startswith("--- /dev/null"):
            pending_old = None
            continue
        new_match = _HUNK_FILE_RE.match(line)
        if new_match:
            current = FileDelta(path=new_match.group(1), created=pending_old is None)
            stats.files.append(current)
            pending_old = None
            continue
        if line.startswith("+++ /dev/null"):
            if pending_old:
                current = FileDelta(path=pending_old, deleted=True)
                stats.files.append(current)
            pending_old = None
            continue
        if current is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current.added += 1
            if len(current.added_lines) < 5000:
                current.added_lines.append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            current.removed += 1
            if len(current.removed_lines) < 5000:
                current.removed_lines.append(line[1:])
    return stats


def matches_any(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern) or path == pattern or path.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def out_of_scope_paths(stats: DiffStats, allowed: list[str]) -> list[str]:
    """Files touched that the bounded task never declared. Empty allow-list = no claim."""
    if not allowed:
        return []
    return [f.path for f in stats.files if not matches_any(f.path, allowed)]


def deleted_comments(stats: DiffStats) -> list[str]:
    """Files where comment/doc lines were removed without an equivalent addition."""
    findings: list[str] = []
    for delta in stats.files:
        if delta.deleted:
            continue
        removed = [line.strip() for line in delta.removed_lines if _COMMENT_RE.match(line)]
        if not removed:
            continue
        added = {line.strip() for line in delta.added_lines if _COMMENT_RE.match(line)}
        orphaned = [line for line in removed if line not in added]
        if orphaned:
            findings.append(f"{delta.path}: {len(orphaned)} comment line(s) removed")
    return findings


def formatting_only_files(stats: DiffStats) -> list[str]:
    return [f.path for f in stats.files if f.formatting_only]


def speculative_findings(stats: DiffStats) -> list[str]:
    findings: list[str] = []
    for delta in stats.files:
        blob = "\n".join(delta.added_lines)
        for pattern, label in _SPECULATIVE_PATTERNS:
            if re.search(pattern, blob, re.IGNORECASE):
                findings.append(f"{delta.path}: {label}")
    return findings


def new_abstractions(stats: DiffStats) -> list[str]:
    findings: list[str] = []
    for delta in stats.files:
        for line in delta.added_lines:
            if _ABSTRACTION_RE.match(line):
                findings.append(f"{delta.path}: {line.strip()[:120]}")
    return findings
