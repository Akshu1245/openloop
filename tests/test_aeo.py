"""Tests for the AEO audit subsystem."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from uloop.aeo import (
    AeoCheckStatus,
    AeoOptions,
    AeoSeverity,
    audit_aeo,
    is_question,
    is_self_contained,
)


def _site(tmp_path: Path, pages: dict[str, str]) -> Path:
    for name, html in pages.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")
    return tmp_path


def _check(report, name):
    return next(c for c in report.checks if c.name == name)


def _findings(report, name):
    return _check(report, name).findings


def _faq_ld(questions: list[str]) -> str:
    payload = {
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q} for q in questions],
    }
    return f'<script type="application/ld+json">{json.dumps(payload)}</script>'


GOOD_ANSWER = (
    "Acme Construction charges between 200 and 400 rupees per square foot for roofing, "
    "depending on the material selected and the roof pitch."
)


def _page(body: str, head: str = "<title>Acme</title>") -> str:
    return f"<html><head>{head}</head><body><h1>Acme Construction</h1>{body}</body></html>"


# --- question detection -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["How much does it cost?", "What areas do you serve?", "Do you offer warranties",
     "Why choose Acme?", "Can I get a quote"],
)
def test_question_headings_detected(text: str):
    assert is_question(text)


@pytest.mark.parametrize("text", ["Our Services", "Roofing", "Contact Us", ""])
def test_non_questions_not_detected(text: str):
    assert not is_question(text)


# --- self-containment ---------------------------------------------------------


def test_answer_opening_with_pronoun_is_not_self_contained():
    assert not is_self_contained("It covers most of the city and nearby areas.")
    assert not is_self_contained("This depends on the size of your roof entirely.")
    assert not is_self_contained("We serve the whole metropolitan region here.")


def test_answer_naming_subject_is_self_contained():
    assert is_self_contained(GOOD_ANSWER)


def test_very_short_answer_is_not_self_contained():
    assert not is_self_contained("Yes.")


# --- discovery ----------------------------------------------------------------


def test_missing_directory_is_skipped(tmp_path: Path):
    report = audit_aeo(tmp_path / "nope")
    assert _check(report, "site_discovery").status == AeoCheckStatus.SKIPPED


def test_no_html_is_skipped(tmp_path: Path):
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    report = audit_aeo(tmp_path)
    assert _check(report, "site_discovery").status == AeoCheckStatus.SKIPPED


# --- question coverage --------------------------------------------------------


def test_too_few_questions_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<h2>Our Services</h2><p>text</p>")})
    report = audit_aeo(root)
    findings = _findings(report, "question_coverage")
    assert any(f.severity == AeoSeverity.HIGH for f in findings)


def test_sufficient_questions_passes(tmp_path: Path):
    body = "".join(
        f"<h2>What is service {i}?</h2><p>{GOOD_ANSWER}</p>" for i in range(3)
    )
    root = _site(tmp_path, {"index.html": _page(body)})
    report = audit_aeo(root)
    assert _findings(report, "question_coverage") == []


# --- direct answers -----------------------------------------------------------


def test_question_with_no_answer_is_high(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<h2>How much does roofing cost?</h2>")})
    report = audit_aeo(root)
    findings = _findings(report, "direct_answers")
    assert any(f.severity == AeoSeverity.HIGH for f in findings)


def test_non_self_contained_answer_flagged(tmp_path: Path):
    root = _site(
        tmp_path,
        {"index.html": _page("<h2>What areas do you serve?</h2><p>It covers most of the city area.</p>")},
    )
    report = audit_aeo(root)
    assert any("self-contained" in f.message for f in _findings(report, "direct_answers"))


def test_good_answer_produces_no_direct_answer_findings(tmp_path: Path):
    root = _site(
        tmp_path,
        {"index.html": _page(f"<h2>How much does roofing cost?</h2><p>{GOOD_ANSWER}</p>")},
    )
    report = audit_aeo(root)
    assert _findings(report, "direct_answers") == []


def test_short_answer_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<h2>Do you offer quotes?</h2><p>Acme offers quotes.</p>")})
    report = audit_aeo(root)
    assert any("only" in f.message for f in _findings(report, "direct_answers"))


# --- FAQ schema parity (the fabrication guard) --------------------------------


def test_faq_schema_claiming_invisible_question_is_critical(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["Do you offer free inspections?"])
    root = _site(
        tmp_path,
        {"index.html": _page(f"<h2>How much does roofing cost?</h2><p>{GOOD_ANSWER}</p>", head=head)},
    )
    report = audit_aeo(root)
    findings = _findings(report, "faq_schema_parity")
    assert any(f.severity == AeoSeverity.CRITICAL for f in findings)


def test_faq_schema_matching_visible_question_passes(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["How much does roofing cost?"])
    root = _site(
        tmp_path,
        {"index.html": _page(f"<h2>How much does roofing cost?</h2><p>{GOOD_ANSWER}</p>", head=head)},
    )
    report = audit_aeo(root)
    assert _findings(report, "faq_schema_parity") == []


def test_faq_parity_ignores_trailing_question_mark_and_case(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["how much does roofing cost"])
    root = _site(
        tmp_path,
        {"index.html": _page(f"<h2>How much does roofing cost?</h2><p>{GOOD_ANSWER}</p>", head=head)},
    )
    report = audit_aeo(root)
    assert _findings(report, "faq_schema_parity") == []


def test_no_faq_schema_produces_no_parity_findings(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(f"<h2>What is X?</h2><p>{GOOD_ANSWER}</p>")})
    report = audit_aeo(root)
    assert _findings(report, "faq_schema_parity") == []


# --- entity clarity -----------------------------------------------------------


def test_entity_check_skipped_without_subject_name(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<p>text</p>")})
    report = audit_aeo(root)
    check = _check(report, "entity_clarity")
    assert check.status == AeoCheckStatus.SKIPPED
    assert check.skipped_reason


def test_missing_subject_name_on_page_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": "<html><body><h1>Home</h1><p>Nothing here.</p></body></html>"})
    report = audit_aeo(root, options=AeoOptions(subject_name="Acme Construction"))
    assert any("not named" in f.message for f in _findings(report, "entity_clarity"))


def test_missing_org_schema_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<p>Acme Construction works here.</p>")})
    report = audit_aeo(root, options=AeoOptions(subject_name="Acme Construction"))
    assert any("Organization" in f.message for f in _findings(report, "entity_clarity"))


# --- provenance ---------------------------------------------------------------


def test_missing_date_and_author_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<p>Acme Construction text.</p>")})
    report = audit_aeo(root, options=AeoOptions(require_provenance=True))
    messages = [f.message for f in _findings(report, "provenance")]
    assert any("date" in m for m in messages)
    assert any("author" in m for m in messages)


def test_time_element_satisfies_date(tmp_path: Path):
    root = _site(
        tmp_path,
        {"index.html": _page('<time datetime="2026-01-15">Jan 15</time><p>Acme text.</p>')},
    )
    report = audit_aeo(root)
    assert report.pages[0].has_date is True


def test_provenance_remediation_forbids_fabrication(tmp_path: Path):
    """The fix text must never suggest inventing a date or author."""
    root = _site(tmp_path, {"index.html": _page("<p>text</p>")})
    report = audit_aeo(root, options=AeoOptions(require_provenance=True))
    for finding in _findings(report, "provenance"):
        assert "Never invent" in finding.remediation or "Never fabricate" in finding.remediation


# --- semantic headings --------------------------------------------------------


def test_vague_heading_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<h2>Welcome</h2><p>text</p>")})
    report = audit_aeo(root)
    assert any("Vague heading" in f.message for f in _findings(report, "semantic_headings"))


def test_specific_heading_not_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page("<h2>Roofing services in Bengaluru</h2><p>text</p>")})
    report = audit_aeo(root)
    assert _findings(report, "semantic_headings") == []


# --- honesty guarantees -------------------------------------------------------


def test_unmeasurable_checks_are_skipped_not_passed(tmp_path: Path):
    """Whether an answer engine cites the content cannot be known offline."""
    root = _site(tmp_path, {"index.html": _page("<p>x</p>")})
    report = audit_aeo(root)
    skipped = {c.name: c for c in report.skipped_checks()}
    assert "answer_engine_citation" in skipped
    assert "schema_validation" in skipped
    for check in skipped.values():
        assert check.skipped_reason
        assert check.status != AeoCheckStatus.PASS


def test_every_finding_has_remediation(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["Invisible question?"])
    root = _site(tmp_path, {"index.html": _page("<h2>Welcome</h2><p>It is here.</p>", head=head)})
    report = audit_aeo(root, options=AeoOptions(subject_name="Acme", require_provenance=True))
    assert report.all_findings()
    for finding in report.all_findings():
        assert finding.remediation.strip()


def test_findings_sorted_by_severity(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["Invisible question?"])
    root = _site(tmp_path, {"index.html": _page("<h2>Welcome</h2><p>It is here.</p>", head=head)})
    report = audit_aeo(root, options=AeoOptions(subject_name="Acme"))
    order = [f.severity for f in report.all_findings()]
    assert order == sorted(order, key=lambda s: list(AeoSeverity).index(s))


def test_blocking_findings_are_critical_and_high_only(tmp_path: Path):
    head = "<title>Acme</title>" + _faq_ld(["Invisible question?"])
    root = _site(tmp_path, {"index.html": _page("<h2>Welcome</h2><p>x</p>", head=head)})
    report = audit_aeo(root)
    for finding in report.blocking_findings():
        assert finding.severity in (AeoSeverity.CRITICAL, AeoSeverity.HIGH)


def test_invalid_jsonld_does_not_crash_audit(tmp_path: Path):
    head = '<title>Acme</title><script type="application/ld+json">{broken</script>'
    root = _site(tmp_path, {"index.html": _page("<h2>What is X?</h2><p>text</p>", head=head)})
    report = audit_aeo(root)
    assert report.pages
