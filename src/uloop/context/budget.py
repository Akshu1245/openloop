"""Prompt token budget — the missing brake on context cost.

The loop already bounds iterations, repairs, wall-clock and (when the host
reports it) dollars. It did not bound the one quantity that actually drives
cost and degrades reasoning: **how many tokens the prompt spends**.

This module closes that gap deterministically, with no model call:

* :func:`estimate_tokens` — a conservative, offline token estimate.
* :func:`enforce_prompt_budget` — section-aware shrinking of a compiled
  prompt until it fits, in a fixed, auditable priority order. Nothing that
  defines *correctness* (goal, bounded task, success criteria, file scope,
  stop condition, return protocol) is ever trimmed; supplemental context is
  degraded to a handle the host can pull on demand with
  ``loop context peek``.

Every trim is recorded in a :class:`BudgetReport` so the evidence directory
shows exactly what the host did *not* see. A silent truncation would be a
new class of honesty gap, so there are none: the prompt itself carries a
visible marker wherever bytes were removed.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any

#: Default ceiling for a single compiled prompt. Chosen to leave room for the
#: host's own system prompt, tool schemas and the file contents it will read,
#: inside a 128k-class window. Override per-run with ``ULOOP_MAX_PROMPT_TOKENS``
#: or ``budget.max_prompt_tokens`` in config.yaml.
DEFAULT_MAX_PROMPT_TOKENS = 24_000

#: Never go below this; a prompt smaller than this cannot carry the invariant
#: sections and a budget that low is an operator mistake, not an instruction.
MIN_PROMPT_TOKENS = 1_200

ENV_VAR = "ULOOP_MAX_PROMPT_TOKENS"

_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
_WORD_RE = re.compile(r"\S+")

#: Sections in the order they are sacrificed. Anything absent from this list is
#: an invariant and is never touched — that is the whole safety property.
TRIM_ORDER: tuple[str, ...] = (
    "Project knowledge graph (evidence-tagged)",
    "Stored context variables",
    "Project context (evidence-backed, local)",
    "Relevant project facts",
    "Architecture decisions",
    "Skills to follow",
    "Design rules",
    "Previous verified failure",
    "Engineering discipline (contract)",
    "Declaration protocol",
    "Permitted commands",
    "Prohibited actions",
)

#: Lines kept when a section is shrunk rather than dropped.
SHRINK_KEEP_LINES = 6

TRIM_MARKER = "*[uloop: trimmed to fit the prompt token budget — pull the full artifact with `loop context peek <name>`]*"
DROP_MARKER = "*[uloop: omitted to fit the prompt token budget — see `.loop/evidence/<run-id>/prompt_budget.json`]*"
HARD_MARKER = "\n\n*[uloop: prompt hard-truncated at the token budget]*\n"


def estimate_tokens(text: str) -> int:
    """Deterministic, offline upper-ish bound on tokens for ``text``.

    Uses the max of the two standard heuristics (chars/4 and words*1.3) so the
    estimate errs high. Erring high is the safe direction: we would rather trim
    slightly too much than hand a host a prompt its window rejects.
    """
    if not text:
        return 0
    chars = math.ceil(len(text) / 4)
    words = math.ceil(len(_WORD_RE.findall(text)) * 1.3)
    return max(chars, words, 1)


def resolve_max_prompt_tokens(configured: int | None = None) -> int:
    """Env override beats config; config beats the default. Floored, never zero."""
    raw = os.environ.get(ENV_VAR)
    value: int | None = None
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = None
    if value is None:
        value = configured if configured is not None else DEFAULT_MAX_PROMPT_TOKENS
    return max(int(value), MIN_PROMPT_TOKENS)


@dataclass
class SectionTrim:
    section: str
    action: str  # "shrunk" | "dropped"
    tokens_before: int
    tokens_after: int


@dataclass
class BudgetReport:
    """What the budget did, in full. Written to evidence next to the prompt."""

    max_tokens: int
    tokens_before: int
    tokens_after: int
    within_budget: bool
    hard_truncated: bool = False
    trims: list[SectionTrim] = field(default_factory=list)

    @property
    def tokens_saved(self) -> int:
        return max(self.tokens_before - self.tokens_after, 0)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tokens_saved"] = self.tokens_saved
        return data


@dataclass
class _Section:
    title: str | None  # None => the preamble before the first "## "
    lines: list[str]

    def render(self) -> str:
        head = [f"## {self.title}"] if self.title else []
        return "\n".join(head + self.lines)


def split_sections(prompt: str) -> list[_Section]:
    sections: list[_Section] = [_Section(None, [])]
    for line in prompt.split("\n"):
        match = _SECTION_RE.match(line)
        if match:
            sections.append(_Section(match.group(1), []))
        else:
            sections[-1].lines.append(line)
    return sections


def _join(sections: list[_Section]) -> str:
    return "\n".join(s.render() for s in sections)


def enforce_prompt_budget(
    prompt: str, max_tokens: int | None = None
) -> tuple[str, BudgetReport]:
    """Shrink ``prompt`` until it fits ``max_tokens``.

    Returns the (possibly trimmed) prompt and a report. The prompt is only ever
    modified inside sections listed in :data:`TRIM_ORDER`; correctness-bearing
    sections are invariant. As a final backstop, if every trimmable section is
    already gone and the prompt still exceeds the budget, it is hard-truncated
    with a visible marker — a bounded prompt is worth more than a complete one
    the host will reject.
    """
    limit = resolve_max_prompt_tokens(max_tokens)
    before = estimate_tokens(prompt)
    report = BudgetReport(
        max_tokens=limit, tokens_before=before, tokens_after=before, within_budget=before <= limit
    )
    if before <= limit:
        return prompt, report

    sections = split_sections(prompt)
    by_title: dict[str, _Section] = {s.title: s for s in sections if s.title}

    # Pass 1: shrink each expendable section to a stub. Pass 2: drop it outright.
    for action in ("shrink", "drop"):
        for title in TRIM_ORDER:
            if estimate_tokens(_join(sections)) <= limit:
                break
            section = by_title.get(title)
            if section is None:
                continue
            body = "\n".join(section.lines)
            tokens_before = estimate_tokens(body)
            if tokens_before == 0:
                continue
            if action == "shrink":
                kept = [ln for ln in section.lines if ln.strip()][:SHRINK_KEEP_LINES]
                if len(kept) >= len([ln for ln in section.lines if ln.strip()]):
                    continue  # nothing to gain; leave it for the drop pass
                section.lines = ["", *kept, "", TRIM_MARKER, ""]
            else:
                section.lines = ["", DROP_MARKER, ""]
            report.trims.append(
                SectionTrim(
                    section=title,
                    action="shrunk" if action == "shrink" else "dropped",
                    tokens_before=tokens_before,
                    tokens_after=estimate_tokens("\n".join(section.lines)),
                )
            )

    out = _join(sections)
    if estimate_tokens(out) > limit:
        # 4 chars/token is the estimator's own floor, so cutting there is safe.
        budget_chars = max(limit * 4 - len(HARD_MARKER), 0)
        out = out[:budget_chars].rstrip() + HARD_MARKER
        report.hard_truncated = True

    report.tokens_after = estimate_tokens(out)
    report.within_budget = report.tokens_after <= limit
    return out, report
