"""Discipline plane: declaration parsing and the four deterministic gates."""

from __future__ import annotations

from uloop.discipline import diffscan, gates
from uloop.discipline.charter import PRINCIPLES, render_charter
from uloop.discipline.ledger import parse_declarations

CLEAN_DIFF = """diff --git a/src/app.py b/src/app.py
--- a/src/app.py
+++ b/src/app.py
@@
-    return None
+    return value
"""

NOTE = """
Did the thing.
ASSUMPTION: the caller always passes a non-empty value
TRADEOFF: skipped caching to keep the change small
"""


def test_charter_has_a_gate_per_principle() -> None:
    assert {p.gate for p in PRINCIPLES} == {"declaration", "simplicity", "surgical", "evidence"}
    assert "Simplicity first" in render_charter()


def test_declaration_parsing_and_none() -> None:
    d = parse_declarations(NOTE)
    assert d.assumptions == ["the caller always passes a non-empty value"]
    assert d.tradeoffs and d.declared and not d.unresolved
    assert parse_declarations("ASSUMPTION: none").explicit_none is True
    assert parse_declarations("").declared is False


def test_unresolved_ambiguity_warns_not_silently_passes() -> None:
    report = gates.evaluate(
        run_id="r",
        diff=CLEAN_DIFF,
        declarations=parse_declarations("AMBIGUITY: which timezone should be used?"),
        verification_ok=True,
    )
    declaration = next(g for g in report.gates if g.name == "declaration")
    assert declaration.status == "warned"
    assert report.score < 100


def test_missing_declaration_fails_on_a_large_diff() -> None:
    big = "diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n" + "\n".join(
        f"+line {i}" for i in range(60)
    )
    report = gates.evaluate(run_id="r", diff=big, verification_ok=True)
    assert next(g for g in report.gates if g.name == "declaration").status == "failed"
    assert report.ok is False


def test_out_of_scope_file_fails_the_surgical_gate() -> None:
    diff = CLEAN_DIFF + """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@
-old
+new
"""
    report = gates.evaluate(
        run_id="r",
        diff=diff,
        allowed_files=["src/*"],
        declarations=parse_declarations(NOTE),
        verification_ok=True,
    )
    surgical = next(g for g in report.gates if g.name == "surgical")
    assert surgical.status == "failed"
    assert any("README.md" in f for f in surgical.findings)


def test_no_allow_list_makes_no_scope_claim() -> None:
    report = gates.evaluate(
        run_id="r", diff=CLEAN_DIFF, declarations=parse_declarations(NOTE), verification_ok=True
    )
    assert next(g for g in report.gates if g.name == "surgical").status == "passed"
    assert report.ok and report.score == 100


def test_line_budget_failure_and_speculative_code() -> None:
    big = "diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n" + "\n".join(
        f"+line {i}" for i in range(500)
    )
    report = gates.evaluate(
        run_id="r", diff=big, declarations=parse_declarations(NOTE), verification_ok=True
    )
    assert next(g for g in report.gates if g.name == "simplicity").status == "failed"

    spec = gates.evaluate(
        run_id="r",
        diff=CLEAN_DIFF.replace("+    return value", "+    # placeholder for future use\n+    pass"),
        declarations=parse_declarations(NOTE),
        verification_ok=True,
    )
    assert next(g for g in spec.gates if g.name == "simplicity").status == "warned"


def test_failed_verification_fails_the_evidence_gate() -> None:
    report = gates.evaluate(
        run_id="r", diff=CLEAN_DIFF, declarations=parse_declarations(NOTE), verification_ok=False
    )
    assert next(g for g in report.gates if g.name == "evidence").status == "failed"


def test_strict_mode_promotes_warnings() -> None:
    diff = CLEAN_DIFF.replace("+    return value", "+    # just in case\n+    return value")
    lenient = gates.evaluate(
        run_id="r", diff=diff, declarations=parse_declarations(NOTE), verification_ok=True
    )
    strict = gates.evaluate(
        run_id="r",
        diff=diff,
        declarations=parse_declarations(NOTE),
        verification_ok=True,
        strict=True,
    )
    assert lenient.ok and not strict.ok


def test_formatting_only_and_comment_deletion_are_detected() -> None:
    fmt = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@
-x = 1
+x   =   1
"""
    stats = diffscan.parse_diff(fmt)
    assert diffscan.formatting_only_files(stats) == ["src/a.py"]

    del_comment = """diff --git a/src/b.py b/src/b.py
--- a/src/b.py
+++ b/src/b.py
@@
-# why this exists
+x = 2
"""
    assert diffscan.deleted_comments(diffscan.parse_diff(del_comment))


def test_untracked_file_parses_as_created() -> None:
    created = "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n+print(1)"
    stats = diffscan.parse_diff(created)
    assert stats.files[0].created and stats.added == 1
