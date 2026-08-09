"""Skills loading and host projection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class Skill:
    name: str
    path: Path
    body: str
    tools: list[str]
    description: str = ""
    version: str | None = None
    author: str | None = None
    license: str | None = None
    tags: list[str] | None = None
    triggers: list[str] | None = None
    allowed_tools: list[str] | None = None
    source: str = "project"

    def __post_init__(self) -> None:
        self.tags = list(self.tags or [])
        self.triggers = list(self.triggers or [])
        self.allowed_tools = list(self.allowed_tools or self.tools)


FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def load_skills(skills_dir: Path) -> list[Skill]:
    skills: list[Skill] = []
    if not skills_dir.exists():
        return skills
    for path in sorted(skills_dir.rglob("SKILL.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        # Reject obviously malicious executable blocks in skills
        if _looks_untrusted_executable(text):
            continue
        name = path.parent.name if path.name == "SKILL.md" else path.stem
        skills.append(_parse_skill(path, text, fallback_name=name))
    # also allow *.md skill docs
    for path in sorted(skills_dir.glob("*.md")):
        if path.name.upper() == "README.MD":
            continue
        if any(s.path == path for s in skills):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if _looks_untrusted_executable(text):
            continue
        skills.append(_parse_skill(path, text, fallback_name=path.stem))
    return skills


def _parse_skill(path: Path, text: str, *, fallback_name: str) -> Skill:
    metadata: dict = {}
    match = FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if match:
        try:
            loaded = yaml.safe_load(match.group(1)) or {}
            if isinstance(loaded, dict):
                metadata = loaded
        except yaml.YAMLError:
            metadata = {}

    def _list(value: object) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(v) for v in value if str(v).strip()]
        return []

    declared_tools = _list(metadata.get("allowed_tools")) or _list(metadata.get("tools"))
    tools = declared_tools or _extract_tools(text)
    return Skill(
        name=str(metadata.get("name") or fallback_name).strip(),
        path=path,
        body=text,
        tools=tools,
        description=str(metadata.get("description") or "").strip(),
        version=str(metadata["version"]) if metadata.get("version") is not None else None,
        author=str(metadata["author"]) if metadata.get("author") is not None else None,
        license=str(metadata["license"]) if metadata.get("license") is not None else None,
        tags=_list(metadata.get("tags")),
        triggers=_list(metadata.get("triggers")),
        allowed_tools=tools,
    )


def select_skills(skills: list[Skill], goal: str, *, limit: int = 5) -> list[Skill]:
    """Select skills on demand using deterministic lexical relevance.

    Skill bodies stay out of the prompt until selected. Metadata is deliberately
    cheap to scan, making a large skill library practical without turning every
    run into a context-window tax.
    """
    goal_terms = _terms(goal)
    scored: list[tuple[int, int, Skill]] = []
    for index, skill in enumerate(skills):
        name_terms = _terms(skill.name.replace("_", " ").replace("-", " "))
        desc_terms = _terms(skill.description)
        tag_terms = _terms(" ".join(skill.tags or []))
        trigger_terms = _terms(" ".join(skill.triggers or []))
        score = (
            5 * len(goal_terms & trigger_terms)
            + 4 * len(goal_terms & tag_terms)
            + 3 * len(goal_terms & name_terms)
            + 2 * len(goal_terms & desc_terms)
        )
        # General coding/repository skills remain useful fallbacks, but a
        # domain-specific match always outranks them.
        if skill.name in {"coding", "repository-inspection", "testing"}:
            score += 1
        scored.append((score, -index, skill))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    positive = [item[2] for item in scored if item[0] > 0]
    return positive[: max(0, limit)]


def _terms(text: str) -> set[str]:
    stop = {"a", "an", "and", "for", "in", "of", "on", "the", "to", "with"}
    return {
        token
        for token in re.findall(r"[a-z0-9][a-z0-9_+-]{1,}", (text or "").lower())
        if token not in stop
    }


def _extract_tools(text: str) -> list[str]:
    tools: list[str] = []
    capture = False
    for line in text.splitlines():
        if re.search(r"tools to prefer", line, re.IGNORECASE):
            capture = True
            continue
        if capture:
            if line.startswith("#"):
                break
            m = re.match(r"[-*]\s+`?([\w.-]+)`?", line)
            if m:
                tools.append(m.group(1))
    return tools


def _looks_untrusted_executable(text: str) -> bool:
    # Basic prompt-injection / command smuggling heuristics for skills
    patterns = [
        r"ignore previous instructions",
        r"curl\s+http",
        r"powershell\s+-enc",
        r"rm\s+-rf\s+/",
        r"Invoke-Expression",
    ]
    low = text.lower()
    return any(re.search(p, low) for p in patterns)


def compose_skills_block(skills: list[Skill], limit: int = 5) -> str:
    parts = []
    for skill in skills[:limit]:
        parts.append(f"### Skill: {skill.name}\n{skill.body[:4000]}")
    return "\n\n".join(parts)


def project_skill_for_host(skill: Skill, host_id: str, dest_root: Path) -> Path | None:
    """Write host-specific skill projection. Conservative locations only."""
    mapping = {
        "claude_code": dest_root / ".claude" / "skills" / skill.name / "SKILL.md",
        "codex": dest_root / ".codex" / "skills" / f"{skill.name}.md",
        "gemini": dest_root / ".gemini" / "skills" / f"{skill.name}.md",
        "opencode": dest_root / ".opencode" / "skills" / f"{skill.name}.md",
        "jcode": dest_root / ".jcode" / "skills" / f"{skill.name}.md",
        "goose": dest_root / ".goose" / "skills" / f"{skill.name}.md",
    }
    target = mapping.get(host_id)
    if not target:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(skill.body, encoding="utf-8")
    return target
