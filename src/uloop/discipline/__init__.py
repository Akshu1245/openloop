"""Discipline plane — Karpathy's four principles as machine-checked controls.

* :mod:`uloop.discipline.charter` — the contract text injected into prompts.
* :mod:`uloop.discipline.ledger` — parsed assumption/ambiguity declarations.
* :mod:`uloop.discipline.diffscan` — pure diff analysis.
* :mod:`uloop.discipline.gates` — four deterministic gates + report.
"""

from uloop.discipline.charter import (
    DECLARATION_TAGS,
    PRINCIPLES,
    PRINCIPLES_BY_KEY,
    Principle,
    render_charter,
    render_declaration_protocol,
)
from uloop.discipline.gates import Budget, DisciplineReport, Gate, evaluate, write_report
from uloop.discipline.ledger import (
    Declarations,
    journal_declarations,
    parse_declarations,
    read_journal,
    read_session_declarations,
)

__all__ = [
    "DECLARATION_TAGS",
    "PRINCIPLES",
    "PRINCIPLES_BY_KEY",
    "Budget",
    "Declarations",
    "DisciplineReport",
    "Gate",
    "Principle",
    "evaluate",
    "journal_declarations",
    "parse_declarations",
    "read_journal",
    "read_session_declarations",
    "render_charter",
    "render_declaration_protocol",
    "write_report",
]
