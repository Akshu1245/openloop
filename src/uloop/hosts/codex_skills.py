"""Validate and safely repair Codex / agents SKILL.md front matter."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

VALID_STATUSES = ("valid", "repaired", "skipped", "still_invalid", "disabled")

_OPEN_FM = re.compile(r"^---\s*$")
_CORRUPT_CLOSE = re.compile(r"^---\s+(\S.*)$")
_YAML_KEY = re.compile(r"^[A-Za-z_][\w-]*\s*:")


@dataclass
class SkillFileReport:
    skill_name: str
    path: str
    status: str  # valid | repaired | skipped | still_invalid | disabled
    reason: str = ""
    backup_path: str | None = None
    disabled_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SkillScanSummary:
    skills_dir: str
    total: int = 0
    valid: int = 0
    repaired: int = 0
    skipped: int = 0
    still_invalid: int = 0
    disabled: int = 0
    reports: list[SkillFileReport] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skills_dir": self.skills_dir,
            "total": self.total,
            "valid": self.valid,
            "repaired": self.repaired,
            "skipped": self.skipped,
            "still_invalid": self.still_invalid,
            "disabled": self.disabled,
            "reports": [r.to_dict() for r in self.reports],
        }


def default_agents_skills_dir() -> Path:
    return Path.home() / ".agents" / "skills"


def default_codex_skills_dirs() -> list[Path]:
    home = Path.home() / ".codex"
    return [
        default_agents_skills_dir(),
        home / "skills",
    ]


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S")


def backup_path_for(path: Path, ts: str | None = None) -> Path:
    stamp = ts or _timestamp()
    return path.with_name(f"{path.name}.bak-{stamp}")


def backup_file(path: Path, ts: str | None = None) -> Path:
    dest = backup_path_for(path, ts)
    dest.write_bytes(path.read_bytes())
    return dest


def _is_single_yaml_mapping(text: str) -> tuple[bool, dict[str, Any] | None, str]:
    """Return (ok, mapping, error). Rejects multi-document YAML."""
    try:
        docs = list(yaml.safe_load_all(text))
    except Exception as exc:  # noqa: BLE001 — surface parse errors
        return False, None, f"yaml_error:{type(exc).__name__}:{exc}"
    docs = [d for d in docs if d is not None]
    if len(docs) == 0:
        return False, None, "empty_yaml"
    if len(docs) > 1:
        return False, None, f"multiple_yaml_documents:{len(docs)}"
    if not isinstance(docs[0], dict):
        return False, None, "yaml_not_mapping"
    return True, docs[0], ""


def split_skill_front_matter(text: str) -> tuple[str | None, str, str]:
    """
    Split SKILL.md into (front_matter_yaml, body, issue).

    Only the opening front-matter block (first line --- ... closing ---) is YAML.
    Later Markdown horizontal rules (---) are left in the body.
    """
    if not text.startswith("---"):
        return None, text, "no_front_matter"

    lines = text.splitlines()
    if not _OPEN_FM.match(lines[0]) and lines[0].strip() != "---":
        # tolerate `--- ` with trailing spaces on opener
        return None, text, "bad_opening_delimiter"

    yaml_lines: list[str] = []
    i = 1
    closed = False
    corrupt_close: str | None = None
    while i < len(lines):
        line = lines[i]
        if _OPEN_FM.match(line):
            closed = True
            i += 1
            break
        m = _CORRUPT_CLOSE.match(line)
        if m:
            corrupt_close = m.group(1).strip()
            closed = True
            i += 1
            break
        yaml_lines.append(line)
        i += 1

    if not closed:
        return None, text, "unclosed_front_matter"

    fm = "\n".join(yaml_lines).strip("\n")
    body = "\n".join(lines[i:])
    if corrupt_close is not None:
        return fm, body, f"corrupt_close:{corrupt_close}"
    return fm, body, ""


def _looks_like_yaml_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if s.startswith("#") and not s.startswith("# "):
        # YAML comment
        return True
    if s.startswith("#"):
        # Markdown heading
        return False
    return bool(_YAML_KEY.match(s) or s.startswith(("- ", "|")))


def _consume_extra_metadata(
    lines: list[str], start: int
) -> tuple[dict[str, Any], int, str | None]:
    """
    After a (possibly corrupt) front-matter close, absorb trailing metadata /
    duplicate front-matter blocks before the real Markdown body.
    """
    i = start
    n = len(lines)
    merged: dict[str, Any] = {}
    hint: str | None = None

    while i < n:
        # skip leading blanks
        while i < n and not lines[i].strip():
            i += 1
        if i >= n:
            break

        # Duplicate clean front matter: --- ... ---
        if _OPEN_FM.match(lines[i]):
            i += 1
            block: list[str] = []
            while i < n and not _OPEN_FM.match(lines[i]) and not _CORRUPT_CLOSE.match(lines[i]):
                if lines[i].strip().startswith("#") and not lines[i].strip().startswith("# "):
                    block.append(lines[i])
                elif lines[i].strip().startswith("#"):
                    break
                else:
                    block.append(lines[i])
                i += 1
            if i < n and _OPEN_FM.match(lines[i]):
                i += 1
            elif i < n and _CORRUPT_CLOSE.match(lines[i]):
                hint = _CORRUPT_CLOSE.match(lines[i]).group(1).strip()  # type: ignore[union-attr]
                i += 1
            ok, mapping, _ = _is_single_yaml_mapping("\n".join(block))
            if ok and mapping:
                # Prefer richer description / metadata from later block
                for k, v in mapping.items():
                    if k not in merged or (
                        k == "description"
                        and isinstance(v, str)
                        and isinstance(merged.get(k), str)
                        and len(v) > len(merged[k])
                    ):
                        merged[k] = v
            continue

        # Loose metadata / license block until clean ---
        if _YAML_KEY.match(lines[i].strip()) or lines[i].strip() in {"Unknown"}:
            block = []
            while i < n:
                if _OPEN_FM.match(lines[i]):
                    i += 1
                    break
                m = _CORRUPT_CLOSE.match(lines[i])
                if m:
                    hint = m.group(1).strip()
                    i += 1
                    break
                if lines[i].strip().startswith("#"):
                    break
                if not _looks_like_yaml_line(lines[i]) and lines[i].strip():
                    break
                # skip non-yaml noise like "Unknown"
                if (
                    lines[i].strip()
                    and not _YAML_KEY.match(lines[i].strip())
                    and lines[i].strip() not in {"Unknown"}
                    and ":" not in lines[i]
                ):
                    # may be license prose left after corrupt close already handled
                    i += 1
                    continue
                block.append(lines[i])
                i += 1
            ok, mapping, _ = _is_single_yaml_mapping("\n".join(block))
            if ok and mapping:
                for k, v in mapping.items():
                    merged.setdefault(k, v)
            continue

        break

    return merged, i, hint


def validate_skill_text(text: str) -> tuple[str, str]:
    """
    Validate skill Markdown.

    Returns (status, reason) where status is valid | invalid.
    """
    fm, body, issue = split_skill_front_matter(text)
    if fm is None:
        return "invalid", issue or "missing_front_matter"
    if issue.startswith("corrupt_close"):
        return "invalid", issue
    ok, mapping, err = _is_single_yaml_mapping(fm)
    if not ok or mapping is None:
        return "invalid", err
    if "name" not in mapping and "description" not in mapping:
        return "invalid", "missing_name_and_description"
    # After a clean close, a second immediate front-matter is invalid for Codex loaders
    rest = body.lstrip("\n")
    if rest.startswith("---"):
        # Only flag when it looks like another YAML FM, not a markdown rule later
        rest_lines = rest.splitlines()
        if len(rest_lines) > 1 and (
            _YAML_KEY.match(rest_lines[1].strip()) if rest_lines[1].strip() else False
        ):
            return "invalid", "duplicate_front_matter"
    return "valid", ""


def repair_skill_text(text: str) -> tuple[str | None, str]:
    """
    Return (repaired_text, reason). repaired_text is None if unrepairable.
    Preserves Markdown body and valid metadata; collapses accidental extra YAML docs.
    """
    if not text.startswith("---"):
        return None, "no_front_matter"

    lines = text.splitlines()
    if lines[0].strip() != "---":
        return None, "bad_opening_delimiter"

    yaml_lines: list[str] = []
    i = 1
    closed = False
    version_hint: str | None = None
    while i < len(lines):
        line = lines[i]
        if _OPEN_FM.match(line):
            closed = True
            i += 1
            break
        m = _CORRUPT_CLOSE.match(line)
        if m:
            version_hint = m.group(1).strip()
            closed = True
            i += 1
            break
        yaml_lines.append(line)
        i += 1

    if not closed:
        return None, "unclosed_front_matter"

    ok, meta, err = _is_single_yaml_mapping("\n".join(yaml_lines))
    if not ok or meta is None:
        # Try multi-doc collapse inside first block
        try:
            docs = [d for d in yaml.safe_load_all("\n".join(yaml_lines)) if d is not None]
        except Exception:  # noqa: BLE001
            return None, err
        merged: dict[str, Any] = {}
        for d in docs:
            if isinstance(d, dict):
                merged.update(d)
        if not merged:
            return None, err
        meta = merged

    extra, body_idx, hint = _consume_extra_metadata(lines, i)
    if hint and not version_hint:
        version_hint = hint
    for k, v in extra.items():
        if k == "description" and isinstance(v, str):
            cur = meta.get("description")
            if not isinstance(cur, str) or len(v) > len(cur):
                meta[k] = v
                continue
        meta.setdefault(k, v)

    if version_hint:
        # Patterns: "1.0.0", "BSD-3-Clause license", "Apache-2.0", "LICENSE", "Unknown"
        if re.match(r"^\d+\.\d+", version_hint):
            meta.setdefault("version", version_hint)
        elif version_hint.upper() not in {"UNKNOWN", "LICENSE"} and "license" not in meta:
            lic = version_hint.replace(" license", "").replace(" License", "").strip()
            if lic and len(lic) < 80:
                meta.setdefault("license", lic)

    if "name" not in meta and "description" not in meta:
        return None, "missing_name_and_description"

    body_lines = lines[body_idx:]
    # Drop a leading blank line duplication; keep body intact otherwise
    while body_lines and body_lines[0].strip() == "":
        body_lines = body_lines[1:]
    body = "\n".join(body_lines)
    if body and not body.endswith("\n"):
        body += "\n"

    # Dump stable YAML (block style for long descriptions)
    dumped = yaml.safe_dump(
        meta,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        width=1000,
    ).rstrip() + "\n"
    repaired = f"---\n{dumped}---\n\n{body}"
    # Ensure repair validates
    status, reason = validate_skill_text(repaired)
    if status != "valid":
        return None, f"repair_still_invalid:{reason}"
    return repaired, "repaired_front_matter"


def disable_skill(skill_dir: Path, reason: str, ts: str | None = None) -> Path:
    """Disable a single skill directory by renaming with .disabled suffix."""
    stamp = ts or _timestamp()
    target = skill_dir.with_name(f"{skill_dir.name}.disabled-{stamp}")
    skill_dir.rename(target)
    marker = target / "DISABLE_REASON.txt"
    marker.write_text(reason + "\n", encoding="utf-8")
    return target


def process_skill_file(
    path: Path,
    *,
    repair: bool = False,
    allow_disable: bool = True,
    ts: str | None = None,
) -> SkillFileReport:
    skill_name = path.parent.name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return SkillFileReport(skill_name, str(path), "skipped", f"read_error:{exc}")

    status, reason = validate_skill_text(text)
    if status == "valid":
        return SkillFileReport(skill_name, str(path), "valid", "ok")

    if not repair:
        return SkillFileReport(skill_name, str(path), "still_invalid", reason)

    repaired, repair_reason = repair_skill_text(text)
    stamp = ts or _timestamp()
    if repaired is None:
        if allow_disable:
            try:
                bak = backup_file(path, stamp)
                disabled = disable_skill(path.parent, repair_reason, stamp)
                return SkillFileReport(
                    skill_name,
                    str(path),
                    "disabled",
                    repair_reason,
                    backup_path=str(bak),
                    disabled_path=str(disabled),
                )
            except OSError as exc:
                return SkillFileReport(
                    skill_name, str(path), "still_invalid", f"disable_failed:{exc}"
                )
        return SkillFileReport(skill_name, str(path), "still_invalid", repair_reason)

    try:
        bak = backup_file(path, stamp)
        path.write_text(repaired, encoding="utf-8", newline="\n")
    except OSError as exc:
        return SkillFileReport(skill_name, str(path), "still_invalid", f"write_error:{exc}")

    return SkillFileReport(
        skill_name,
        str(path),
        "repaired",
        repair_reason,
        backup_path=str(bak),
    )


def scan_skills_dir(
    skills_dir: Path,
    *,
    repair: bool = False,
    allow_disable: bool = True,
) -> SkillScanSummary:
    summary = SkillScanSummary(skills_dir=str(skills_dir))
    if not skills_dir.is_dir():
        summary.reports.append(
            SkillFileReport("", str(skills_dir), "skipped", "skills_dir_missing")
        )
        summary.skipped = 1
        return summary

    stamp = _timestamp()
    for child in sorted(skills_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name.startswith("."):
            continue
        if ".disabled" in child.name:
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        summary.total += 1
        report = process_skill_file(
            skill_md, repair=repair, allow_disable=allow_disable, ts=stamp
        )
        summary.reports.append(report)
        bucket = report.status
        if bucket == "valid":
            summary.valid += 1
        elif bucket == "repaired":
            summary.repaired += 1
        elif bucket == "skipped":
            summary.skipped += 1
        elif bucket == "disabled":
            summary.disabled += 1
        else:
            summary.still_invalid += 1
    return summary


def skills_health_ok(summary: SkillScanSummary) -> bool:
    return summary.still_invalid == 0 and summary.disabled == 0 and summary.total >= 0
