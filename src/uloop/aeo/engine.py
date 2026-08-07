"""
AEO audit engine.

Reuses the SEO HTML parser for structural extraction and adds
answer-engine-specific analysis:

  - question-shaped headings and whether the text under them answers
    directly, in the first sentence or two
  - self-containment: an answer that only makes sense in page context
    cannot be quoted correctly by an answer engine
  - FAQPage schema parity: schema questions must match visible questions
    (marking up content that is not on the page is a policy violation and
    a fabrication risk)
  - entity clarity: is the business/subject named consistently
  - provenance signals: author and date presence

Hard boundary: this checks whether provenance signals are PRESENT and
CONSISTENT. It cannot verify that a stated author or date is true, and it
never reports "authoritative" — only "the signals a reader or engine
looks for are present or missing".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

from uloop.aeo.models import (
    AeoCheckResult,
    AeoCheckStatus,
    AeoFinding,
    AeoReport,
    AeoSeverity,
    PageAeoAudit,
    QuestionBlock,
)

QUESTION_WORDS = (
    "what", "why", "how", "when", "where", "who", "which", "can", "do", "does",
    "is", "are", "should", "will", "am",
)

DIRECT_ANSWER_MAX_WORDS = 60
MIN_ANSWER_WORDS = 12

# Pronouns/deictic openers that make an answer non-self-contained when it
# is the very first thing in the answer.
_CONTEXT_DEPENDENT_OPENERS = (
    "it ", "this ", "that ", "these ", "those ", "they ", "he ", "she ",
    "we ", "our ", "here ", "there ", "above ", "below ",
)

_DATE_PATTERNS = (
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}\s+\w+\s+\d{4}\b"),
    re.compile(r"\b\w+\s+\d{1,2},\s*\d{4}\b"),
)


@dataclass
class AeoOptions:
    subject_name: str | None = None
    min_questions_per_site: int = 3
    require_provenance: bool = False


class _AeoParser(HTMLParser):
    """Collects headings with the body text that follows each one."""

    _SKIP: ClassVar[set[str]] = {"script", "style", "noscript", "template"}
    _HEADINGS: ClassVar[set[str]] = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: list[tuple[int, str, list[str]]] = []
        self.title: str | None = None
        self.jsonld: list[str] = []
        self.meta: dict[str, str] = {}
        self.text_parts: list[str] = []
        self._suppress = 0
        self._in_title = False
        self._in_heading: int | None = None
        self._heading_buf: list[str] = []
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._time_datetime: str | None = None
        self._class_hints: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag in self._SKIP:
            self._suppress += 1
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (attr.get("name") or attr.get("property") or "").lower()
            if key:
                self.meta[key] = attr.get("content", "")
        elif tag == "time" and attr.get("datetime"):
            self._time_datetime = attr["datetime"]
        elif tag in self._HEADINGS:
            self._flush_heading()
            self._in_heading = int(tag[1])
            self._heading_buf = []
        elif tag == "script" and attr.get("type", "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._jsonld_buf = []
        cls = attr.get("class", "") + " " + attr.get("rel", "") + " " + attr.get("itemprop", "")
        if cls.strip():
            self._class_hints.append(cls.lower())

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._suppress:
            self._suppress -= 1
        if tag == "title":
            self._in_title = False
        elif tag in self._HEADINGS and self._in_heading is not None:
            text = " ".join("".join(self._heading_buf).split())
            self.sections.append((self._in_heading, text, []))
            self._in_heading = None
            self._heading_buf = []
        elif tag == "script" and self._in_jsonld:
            self.jsonld.append("".join(self._jsonld_buf))
            self._in_jsonld = False
            self._jsonld_buf = []

    def _flush_heading(self) -> None:
        if self._in_heading is not None:
            text = " ".join("".join(self._heading_buf).split())
            self.sections.append((self._in_heading, text, []))
            self._in_heading = None
            self._heading_buf = []

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title or "") + data.strip()
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._in_heading is not None:
            self._heading_buf.append(data)
            return
        if self._suppress:
            return
        self.text_parts.append(data)
        if self.sections:
            self.sections[-1][2].append(data)

    @property
    def class_hints(self) -> str:
        return " ".join(self._class_hints)

    @property
    def time_datetime(self) -> str | None:
        return self._time_datetime


def is_question(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.endswith("?"):
        return True
    first = stripped.split()[0].lower().strip(",:")
    return first in QUESTION_WORDS


def first_sentence(text: str) -> str:
    cleaned = " ".join(text.split())
    match = re.search(r"(.+?[.!?])(\s|$)", cleaned)
    return (match.group(1) if match else cleaned).strip()


def is_self_contained(answer: str, *, subject_name: str | None = None) -> bool:
    """An answer an engine can quote in isolation.

    Fails when it opens with a pronoun or deictic reference that only
    resolves from surrounding page context.
    """
    sentence = first_sentence(answer)
    if not sentence:
        return False
    lowered = sentence.lower().lstrip()
    if lowered.startswith(_CONTEXT_DEPENDENT_OPENERS):
        return False
    return len(sentence.split()) >= 4


def _extract_faq_questions(blocks: list[str]) -> tuple[list[str], bool]:
    """Return (questions, saw_invalid_json) from FAQPage JSON-LD."""
    questions: list[str] = []
    invalid = False
    for block in blocks:
        text = block.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            invalid = True
            continue
        nodes = payload if isinstance(payload, list) else [payload]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            for item in graph if isinstance(graph, list) else [node]:
                if not isinstance(item, dict):
                    continue
                entities = item.get("mainEntity")
                if isinstance(entities, dict):
                    entities = [entities]
                if not isinstance(entities, list):
                    continue
                for entity in entities:
                    if isinstance(entity, dict) and entity.get("@type") == "Question":
                        name = entity.get("name")
                        if isinstance(name, str):
                            questions.append(name.strip())
    return questions, invalid


def _jsonld_types(blocks: list[str]) -> list[str]:
    types: list[str] = []
    for block in blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        for node in payload if isinstance(payload, list) else [payload]:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            for item in graph if isinstance(graph, list) else [node]:
                if not isinstance(item, dict):
                    continue
                value = item.get("@type")
                if isinstance(value, str):
                    types.append(value)
                elif isinstance(value, list):
                    types.extend(v for v in value if isinstance(v, str))
    return types


def parse_aeo_page(path: Path, root: Path, *, options: AeoOptions) -> PageAeoAudit:
    parser = _AeoParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    parser._flush_heading()
    parser.close()

    faq_questions, _ = _extract_faq_questions(parser.jsonld)
    types = _jsonld_types(parser.jsonld)

    blocks: list[QuestionBlock] = []
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        rel = path.name

    for level, heading, body_parts in parser.sections:
        if not is_question(heading):
            continue
        answer = " ".join(" ".join(body_parts).split())
        blocks.append(
            QuestionBlock(
                question=heading,
                heading_level=level,
                answer_text=answer,
                answer_word_count=len(answer.split()),
                first_sentence=first_sentence(answer),
                self_contained=is_self_contained(answer, subject_name=options.subject_name),
                location=rel,
            )
        )

    hints = parser.class_hints
    has_author = (
        "author" in parser.meta
        or "article:author" in parser.meta
        or "author" in hints
        or "Person" in types
    )
    full_text = " ".join(" ".join(parser.text_parts).split())
    date_value = parser.time_datetime or parser.meta.get("article:published_time")
    if not date_value:
        for pattern in _DATE_PATTERNS:
            found = pattern.search(full_text)
            if found:
                date_value = found.group(0)
                break

    entity_names: list[str] = []
    if options.subject_name and options.subject_name.lower() in full_text.lower():
        entity_names.append(options.subject_name)

    return PageAeoAudit(
        path=rel,
        title=(parser.title or "").strip() or None,
        entity_names=entity_names,
        question_blocks=blocks,
        faq_schema_questions=faq_questions,
        structured_data_types=types,
        has_author=has_author,
        has_date=bool(date_value),
        date_value=date_value,
        heading_texts=[h for _, h, _ in parser.sections],
        word_count=len(full_text.split()),
    )


def _f(check, severity, location, message, remediation, evidence=None) -> AeoFinding:
    return AeoFinding(
        check=check,
        severity=severity,
        location=location,
        message=message,
        remediation=remediation,
        evidence=evidence,
    )


def check_question_coverage(pages: list[PageAeoAudit], options: AeoOptions) -> AeoCheckResult:
    total = sum(len(p.question_blocks) for p in pages)
    findings: list[AeoFinding] = []
    if total < options.min_questions_per_site:
        findings.append(
            _f(
                "question_coverage", AeoSeverity.HIGH, "site",
                f"Only {total} question-shaped heading(s) found across the site.",
                "Add sections that pose real customer questions as headings and answer "
                "them directly, so answer engines can quote them.",
            )
        )
    return AeoCheckResult(
        name="question_coverage",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def check_direct_answers(pages: list[PageAeoAudit]) -> AeoCheckResult:
    findings: list[AeoFinding] = []
    for page in pages:
        for block in page.question_blocks:
            if block.answer_word_count == 0:
                findings.append(
                    _f(
                        "direct_answers", AeoSeverity.HIGH, page.path,
                        f"Question heading '{block.question[:50]}' has no answer text.",
                        "Answer the question immediately below the heading.",
                    )
                )
                continue
            if block.answer_word_count < MIN_ANSWER_WORDS:
                findings.append(
                    _f(
                        "direct_answers", AeoSeverity.MEDIUM, page.path,
                        f"Answer to '{block.question[:40]}' is only "
                        f"{block.answer_word_count} words.",
                        "Give a complete answer of at least a sentence or two.",
                    )
                )
            if not block.self_contained:
                findings.append(
                    _f(
                        "direct_answers", AeoSeverity.MEDIUM, page.path,
                        f"Answer to '{block.question[:40]}' is not self-contained.",
                        "Rewrite the opening sentence so it makes sense quoted alone — "
                        "name the subject instead of opening with 'It', 'This', or 'We'.",
                        evidence=block.first_sentence[:120],
                    )
                )
            if len(block.first_sentence.split()) > DIRECT_ANSWER_MAX_WORDS:
                findings.append(
                    _f(
                        "direct_answers", AeoSeverity.LOW, page.path,
                        f"Opening sentence for '{block.question[:40]}' is long "
                        f"({len(block.first_sentence.split())} words).",
                        "Lead with a short, direct answer; elaborate afterwards.",
                    )
                )
    return AeoCheckResult(
        name="direct_answers",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def check_faq_schema_parity(pages: list[PageAeoAudit]) -> AeoCheckResult:
    """FAQ schema must describe questions actually visible on the page.

    Marking up invisible content violates search engine guidelines and is
    the AEO equivalent of fabricating evidence.
    """
    findings: list[AeoFinding] = []
    for page in pages:
        if not page.faq_schema_questions:
            continue
        visible = {q.question.strip().lower().rstrip("?") for q in page.question_blocks}
        for schema_q in page.faq_schema_questions:
            normalized = schema_q.strip().lower().rstrip("?")
            if normalized not in visible:
                findings.append(
                    _f(
                        "faq_schema_parity", AeoSeverity.CRITICAL, page.path,
                        f"FAQ schema declares a question not visible on the page: "
                        f"'{schema_q[:50]}'.",
                        "Only mark up questions that appear in the visible page content, "
                        "or remove the schema entry.",
                        evidence=schema_q[:120],
                    )
                )
    return AeoCheckResult(
        name="faq_schema_parity",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def check_entity_clarity(pages: list[PageAeoAudit], options: AeoOptions) -> AeoCheckResult:
    findings: list[AeoFinding] = []
    if not options.subject_name:
        return AeoCheckResult(
            name="entity_clarity",
            status=AeoCheckStatus.SKIPPED,
            skipped_reason="No subject name supplied (--subject-name); cannot check entity consistency.",
        )
    missing = [p.path for p in pages if options.subject_name not in p.entity_names]
    if missing:
        findings.append(
            _f(
                "entity_clarity", AeoSeverity.MEDIUM, ", ".join(missing[:5]),
                f"'{options.subject_name}' is not named on {len(missing)} page(s).",
                "State the business name explicitly on every page so answer engines can "
                "resolve the entity.",
            )
        )
    org_types = {"LocalBusiness", "Organization", "Corporation"}
    if not any(set(p.structured_data_types) & org_types for p in pages):
        findings.append(
            _f(
                "entity_clarity", AeoSeverity.MEDIUM, "site",
                "No Organization/LocalBusiness structured data found.",
                "Add machine-readable entity data matching the visible name, address, "
                "and contact details.",
            )
        )
    return AeoCheckResult(
        name="entity_clarity",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def check_provenance(pages: list[PageAeoAudit], options: AeoOptions) -> AeoCheckResult:
    """Presence-only check.

    Cannot and does not verify that any stated author or date is truthful.
    """
    findings: list[AeoFinding] = []
    severity = AeoSeverity.MEDIUM if options.require_provenance else AeoSeverity.LOW
    for page in pages:
        if not page.has_date:
            findings.append(
                _f(
                    "provenance", severity, page.path,
                    "No publication or updated date is visible.",
                    "Show a real published/updated date. Never invent one.",
                )
            )
        if not page.has_author:
            findings.append(
                _f(
                    "provenance", AeoSeverity.LOW, page.path,
                    "No author or organization attribution found.",
                    "Attribute the content to the real author or the organization. "
                    "Never fabricate authorship.",
                )
            )
    return AeoCheckResult(
        name="provenance",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def check_semantic_headings(pages: list[PageAeoAudit]) -> AeoCheckResult:
    findings: list[AeoFinding] = []
    vague = {"welcome", "about", "info", "information", "more", "details", "overview", "misc"}
    for page in pages:
        for heading in page.heading_texts:
            normalized = heading.strip().lower().rstrip(":")
            if normalized in vague:
                findings.append(
                    _f(
                        "semantic_headings", AeoSeverity.LOW, page.path,
                        f"Vague heading: '{heading}'.",
                        "Use a heading that states the topic or asks the customer's "
                        "actual question.",
                    )
                )
    return AeoCheckResult(
        name="semantic_headings",
        status=AeoCheckStatus.FAIL if findings else AeoCheckStatus.PASS,
        findings=findings,
    )


def _live_only() -> list[AeoCheckResult]:
    return [
        AeoCheckResult(
            name="answer_engine_citation",
            status=AeoCheckStatus.SKIPPED,
            skipped_reason="Whether an answer engine actually cites this content cannot be "
            "determined offline, or reliably predicted at all.",
        ),
        AeoCheckResult(
            name="schema_validation",
            status=AeoCheckStatus.SKIPPED,
            skipped_reason="Full schema.org property validation requires an external "
            "validator; JSON-LD is parsed and type-checked only.",
        ),
    ]


def audit_aeo(root: Path, *, options: AeoOptions | None = None) -> AeoReport:
    options = options or AeoOptions()
    root = Path(root)
    report = AeoReport(root=str(root))

    if not root.is_dir():
        report.checks.append(
            AeoCheckResult(
                name="site_discovery",
                status=AeoCheckStatus.SKIPPED,
                skipped_reason=f"Build directory not found: {root}",
            )
        )
        return report

    html_files = sorted(p for p in root.rglob("*.html") if p.is_file())
    if not html_files:
        report.checks.append(
            AeoCheckResult(
                name="site_discovery",
                status=AeoCheckStatus.SKIPPED,
                skipped_reason=f"No .html files found under {root}",
            )
        )
        return report

    report.pages = [parse_aeo_page(p, root, options=options) for p in html_files]
    report.checks = [
        check_question_coverage(report.pages, options),
        check_direct_answers(report.pages),
        check_faq_schema_parity(report.pages),
        check_entity_clarity(report.pages, options),
        check_provenance(report.pages, options),
        check_semantic_headings(report.pages),
        *_live_only(),
    ]
    return report
