"""Skills loading and host projection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    name: str
    path: Path
    body: str
    tools: list[str]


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
        tools = _extract_tools(text)
        skills.append(Skill(name=name, path=path, body=text, tools=tools))
    # also allow *.md skill docs
    for path in sorted(skills_dir.glob("*.md")):
        if path.name.upper() == "README.MD":
            continue
        if any(s.path == path for s in skills):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if _looks_untrusted_executable(text):
            continue
        skills.append(Skill(name=path.stem, path=path, body=text, tools=_extract_tools(text)))
    return skills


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
