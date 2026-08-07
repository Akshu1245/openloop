"""
Research engine.

Takes a topic, plans queries, runs them through a provider, deduplicates
and ranks the results, and produces a ResearchReport whose claims carry
explicit confidence levels.

What this engine deliberately does NOT do: decide that something is true
because it appeared in a search result. It records what was found, how
many independent sources support it, and how authoritative those sources
look. Turning that into published copy is the content agent's job, and it
may only use `report.publishable_claims()`.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from uloop.research.models import (
    Claim,
    ConfidenceLevel,
    ConflictNote,
    ResearchReport,
    Source,
    SourceType,
    classify_source_type,
    normalize_url,
)
from uloop.research.providers import ProviderUnavailableError, SearchProvider

# Authority weights per source type. Transparent and tunable; these are
# heuristics for ordering evidence, not judgments of truth.
_TYPE_WEIGHTS = {
    SourceType.PRIMARY: 0.9,
    SourceType.SECONDARY: 0.6,
    SourceType.UNKNOWN: 0.4,
    SourceType.AGGREGATOR: 0.2,
}


@dataclass
class ResearchOptions:
    max_queries: int = 6
    results_per_query: int = 8
    max_sources: int = 40
    subject_domain: str | None = None


def plan_queries(topic: str, questions: list[str], *, limit: int = 6) -> list[str]:
    """Turn a topic plus explicit questions into concrete search queries.

    Deterministic and inspectable: no model call. Explicit questions win;
    the topic itself is the fallback query.
    """
    queries: list[str] = []
    seen: set[str] = set()

    def _add(query: str) -> None:
        text = " ".join(query.split()).strip()
        if not text:
            return
        key = text.lower()
        if key in seen:
            return
        seen.add(key)
        queries.append(text)

    _add(topic)
    for question in questions:
        # A question mark helps some engines; the topic gives context to
        # questions written as fragments.
        _add(question)
        if topic.lower() not in question.lower():
            _add(f"{topic} {question}")
    return queries[:limit]


def score_authority(source_type: SourceType, *, has_date: bool, snippet_length: int) -> float:
    """Combine type weight with weak quality signals. Bounded to [0, 1]."""
    score = _TYPE_WEIGHTS.get(source_type, 0.4)
    if has_date:
        score += 0.05
    if snippet_length >= 120:
        score += 0.05
    return max(0.0, min(1.0, round(score, 3)))


def _independent(sources: list[Source]) -> int:
    """Count distinct registrable-ish hosts.

    Two pages on the same domain are not independent corroboration, which
    is exactly the mistake that makes single-source claims look verified.
    """
    hosts = set()
    for source in sources:
        host = urlparse(source.normalized_url).netloc
        parts = host.split(".")
        hosts.add(".".join(parts[-2:]) if len(parts) >= 2 else host)
    return len(hosts)


class ResearchEngine:
    def __init__(self, provider: SearchProvider) -> None:
        self.provider = provider

    def gather(
        self,
        topic: str,
        questions: list[str] | None = None,
        *,
        options: ResearchOptions | None = None,
    ) -> ResearchReport:
        """Run the research pass. Raises ProviderUnavailableError if the
        backend cannot serve queries -- callers must not treat that as
        'no evidence found'."""
        options = options or ResearchOptions()
        questions = questions or []
        report = ResearchReport(
            topic=topic, questions=list(questions), provider_used=self.provider.name
        )

        if not self.provider.available():
            raise ProviderUnavailableError(
                f"provider '{self.provider.name}' is not available; "
                "configure SearXNG or a local document directory"
            )

        queries = plan_queries(topic, questions, limit=options.max_queries)
        by_normalized: dict[str, Source] = {}
        hits_per_query: dict[str, list[str]] = {}

        for query in queries:
            # ProviderUnavailableError propagates deliberately: a backend
            # outage must never be reported as 'no evidence found'.
            hits = self.provider.search(query, limit=options.results_per_query)
            found: list[str] = []
            for hit in hits:
                normalized = normalize_url(hit.url)
                existing = by_normalized.get(normalized)
                if existing is not None:
                    found.append(existing.source_id)
                    continue
                if len(by_normalized) >= options.max_sources:
                    continue
                source_type = classify_source_type(
                    hit.url, subject_domain=options.subject_domain
                )
                source = Source(
                    url=hit.url,
                    normalized_url=normalized,
                    title=hit.title,
                    snippet=hit.snippet,
                    source_type=source_type,
                    published_at=hit.published_at,
                    provider=self.provider.name,
                    authority_score=score_authority(
                        source_type,
                        has_date=bool(hit.published_at),
                        snippet_length=len(hit.snippet or ""),
                    ),
                )
                by_normalized[normalized] = source
                found.append(source.source_id)
            hits_per_query[query] = found

        report.sources = sorted(
            by_normalized.values(), key=lambda s: s.authority_score, reverse=True
        )

        # Any question that produced no sources is reported as unanswered
        # rather than quietly dropped.
        for question in questions:
            matched = any(
                hits_per_query.get(q)
                for q in queries
                if question.lower() in q.lower() or q.lower() == topic.lower()
            )
            if not matched:
                report.unanswered.append(question)

        return report

    def assess_claim(
        self, report: ResearchReport, question: str, statement: str, source_ids: list[str]
    ) -> Claim:
        """Assign a confidence level from independent corroboration.

        VERIFIED requires two or more *independent hosts*; a single domain
        citing itself twice stays SUPPORTED.
        """
        sources = [s for s in (report.source_by_id(sid) for sid in source_ids) if s is not None]
        if not sources:
            return Claim(
                question=question,
                statement=statement,
                confidence=ConfidenceLevel.ASSUMED,
                source_ids=[],
                note="no source located; requires human confirmation before publishing",
            )
        independent = _independent(sources)
        if independent >= 2:
            confidence = ConfidenceLevel.VERIFIED
        else:
            confidence = ConfidenceLevel.SUPPORTED
        return Claim(
            question=question,
            statement=statement,
            confidence=confidence,
            source_ids=[s.source_id for s in sources],
            note=f"{independent} independent host(s)",
        )

    @staticmethod
    def record_conflict(
        report: ResearchReport, question: str, positions: list[str], source_ids: list[str]
    ) -> ConflictNote:
        """Record disagreement instead of silently picking a winner."""
        note = ConflictNote(question=question, positions=positions, source_ids=source_ids)
        report.conflicts.append(note)
        return note
