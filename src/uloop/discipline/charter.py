"""The discipline charter — Karpathy's four principles as a machine-checked contract.

Derived from Andrej Karpathy's public observations on LLM coding pitfalls
(wrong silent assumptions, unmanaged confusion, overcomplication, orthogonal
edits). Most projects encode these as prose in ``CLAUDE.md`` / ``AGENTS.md``
and hope the model complies. Universal Loop treats them as a *contract*:

1. the charter is injected into every bounded-execution prompt, and
2. every principle has a deterministic gate that runs on the resulting diff
   (:mod:`uloop.discipline.gates`), so a violation is evidence, not vibes.

Nothing here calls a model. The charter is static text; the gates are pure
functions over the diff and the declared scope.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Principle:
    key: str
    title: str
    rule: str
    checks: tuple[str, ...]
    gate: str


PRINCIPLES: tuple[Principle, ...] = (
    Principle(
        key="think_before_coding",
        title="Think before coding",
        rule=(
            "Do not assume on the operator's behalf. Declare every assumption you rely on, "
            "name every ambiguity you could not resolve, surface tradeoffs, and push back "
            "when a simpler or safer approach exists."
        ),
        checks=(
            "State assumptions explicitly instead of picking one interpretation silently.",
            "If the goal admits two readings, list both and say which you took and why.",
            "If you are confused, name what is unclear and stop rather than guessing.",
        ),
        gate="declaration",
    ),
    Principle(
        key="simplicity_first",
        title="Simplicity first",
        rule=(
            "Write the minimum code that satisfies the bounded task. Nothing speculative: "
            "no unrequested features, no abstractions for single-use code, no configurability "
            "nobody asked for, no error handling for impossible states."
        ),
        checks=(
            "If 200 lines could be 50, write 50.",
            "No new abstraction layer unless a second caller exists today.",
            "No 'for future use' code, flags, or hooks.",
        ),
        gate="simplicity",
    ),
    Principle(
        key="surgical_changes",
        title="Surgical changes",
        rule=(
            "Touch only what the task requires. Do not improve adjacent code, comments or "
            "formatting. Match existing style. Clean up only the orphans your own change "
            "created; mention pre-existing dead code instead of deleting it."
        ),
        checks=(
            "Every changed line must trace directly to the bounded task.",
            "Do not reformat, rename or re-order untouched code.",
            "Do not delete comments or docs you did not need to change.",
        ),
        gate="surgical",
    ),
    Principle(
        key="goal_driven",
        title="Goal-driven execution",
        rule=(
            "Define verifiable success criteria before editing, then loop until the "
            "verification evidence — not your own narration — says the goal is met."
        ),
        checks=(
            "Prefer a failing test that encodes the goal before the fix.",
            "Never claim success without command output or a diff to back it.",
            "Report blocked honestly instead of reporting a partial win as done.",
        ),
        gate="evidence",
    ),
)

PRINCIPLES_BY_KEY = {p.key: p for p in PRINCIPLES}

#: Tags the host is asked to emit; parsed by :mod:`uloop.discipline.ledger`.
DECLARATION_TAGS = ("ASSUMPTION", "AMBIGUITY", "TRADEOFF", "PUSHBACK", "OUT_OF_SCOPE")


def render_charter() -> str:
    """The prompt block injected into every bounded-execution prompt."""
    lines = [
        "The following four principles are contractual, not advisory. Each one is",
        "checked deterministically against your diff after the session — a violation",
        "becomes recorded evidence and can fail the run.",
        "",
    ]
    for index, principle in enumerate(PRINCIPLES, start=1):
        lines.append(f"{index}. **{principle.title}** — {principle.rule}")
        lines.extend(f"   - {check}" for check in principle.checks)
        lines.append("")
    return "\n".join(lines).rstrip()


def render_declaration_protocol() -> str:
    """Instructions for the machine-readable declaration block."""
    lines = [
            "Before you finish, append a declaration block. One tag per line, plain text,",
            "no code fences. It is parsed literally, so keep each entry to a single line:",
            "",
            "```",
            "ASSUMPTION: <something you took as true without being told>",
            "AMBIGUITY: <something you could not resolve — say what you need>",
            "TRADEOFF: <choice you made and what it costs>",
            "PUSHBACK: <where the requested approach looks wrong, if anywhere>",
            "OUT_OF_SCOPE: <problem you noticed but deliberately did not touch>",
            "```",
            "",
            "Write `ASSUMPTION: none` only if you genuinely relied on nothing unstated.",
            "An empty declaration block on a non-trivial change fails the discipline gate:",
            "silence is treated as an unmanaged assumption, not as certainty.",
    ]
    return "\n".join(lines)
