"""Tests for the source-grounded research subsystem."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from uloop.research import (
    Claim,
    ConfidenceLevel,
    LocalDocumentProvider,
    NullProvider,
    ProviderUnavailableError,
    ResearchEngine,
    ResearchOptions,
    ResearchReport,
    SearchHit,
    Source,
    SourceType,
    build_provider,
    plan_queries,
)
from uloop.research.models import classify_source_type, normalize_url


class FakeProvider:
    name = "fake"

    def __init__(self, hits: list[SearchHit], *, available: bool = True) -> None:
        self.hits = hits
        self._available = available
        self.queries: list[str] = []

    def available(self) -> bool:
        return self._available

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]:
        self.queries.append(query)
        return self.hits[:limit]


# --- URL normalization / dedup -------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("https://example.com/a", "https://www.example.com/a"),
        ("https://example.com/a", "https://example.com/a/"),
        ("https://example.com/a", "https://example.com/a#section"),
        ("https://example.com/a", "https://example.com/a?utm_source=news"),
        ("https://EXAMPLE.com/a", "https://example.com/a"),
    ],
)
def test_urls_that_should_normalize_identically(left: str, right: str):
    assert normalize_url(left) == normalize_url(right)


def test_meaningful_query_params_are_preserved():
    assert normalize_url("https://example.com/p?id=7") != normalize_url("https://example.com/p?id=8")


# --- source classification -----------------------------------------------------


def test_government_and_standards_domains_are_primary():
    assert classify_source_type("https://karnataka.gov.in/x") == SourceType.PRIMARY
    assert classify_source_type("https://www.w3.org/TR/x") == SourceType.PRIMARY


def test_subject_own_domain_is_primary():
    assert (
        classify_source_type("https://acme.in/about", subject_domain="acme.in")
        == SourceType.PRIMARY
    )
    assert (
        classify_source_type("https://blog.acme.in/x", subject_domain="acme.in")
        == SourceType.PRIMARY
    )


def test_directory_sites_are_aggregators():
    assert classify_source_type("https://justdial.com/x") == SourceType.AGGREGATOR
    assert classify_source_type("https://pinterest.com/x") == SourceType.AGGREGATOR


def test_ordinary_sites_are_secondary():
    assert classify_source_type("https://some-trade-magazine.com/x") == SourceType.SECONDARY


# --- claim confidence rules ----------------------------------------------------


def test_verified_claim_requires_two_sources():
    with pytest.raises(ValidationError):
        Claim(
            question="q",
            statement="s",
            confidence=ConfidenceLevel.VERIFIED,
            source_ids=["only_one"],
        )


def test_supported_claim_requires_at_least_one_source():
    with pytest.raises(ValidationError):
        Claim(question="q", statement="s", confidence=ConfidenceLevel.SUPPORTED, source_ids=[])


def test_assumed_claim_may_have_no_source():
    claim = Claim(question="q", statement="s", confidence=ConfidenceLevel.ASSUMED)
    assert claim.source_ids == []


def test_same_domain_twice_is_not_verified():
    """Two pages on one site are not independent corroboration."""
    report = ResearchReport(topic="t")
    a = Source(url="https://acme.in/a", provider="fake")
    b = Source(url="https://acme.in/b", provider="fake")
    report.sources = [a, b]
    engine = ResearchEngine(FakeProvider([]))
    claim = engine.assess_claim(report, "q", "s", [a.source_id, b.source_id])
    assert claim.confidence == ConfidenceLevel.SUPPORTED


def test_two_independent_hosts_are_verified():
    report = ResearchReport(topic="t")
    a = Source(url="https://acme.in/a", provider="fake")
    b = Source(url="https://karnataka.gov.in/r", provider="fake")
    report.sources = [a, b]
    engine = ResearchEngine(FakeProvider([]))
    claim = engine.assess_claim(report, "q", "s", [a.source_id, b.source_id])
    assert claim.confidence == ConfidenceLevel.VERIFIED


def test_claim_without_located_source_becomes_assumed():
    report = ResearchReport(topic="t")
    engine = ResearchEngine(FakeProvider([]))
    claim = engine.assess_claim(report, "q", "s", ["missing_id"])
    assert claim.confidence == ConfidenceLevel.ASSUMED
    assert "human confirmation" in (claim.note or "")


# --- publishable vs needs-confirmation ----------------------------------------


def test_only_sourced_claims_are_publishable():
    report = ResearchReport(topic="t")
    source = Source(url="https://a.com/1", provider="fake")
    other = Source(url="https://b.com/1", provider="fake")
    report.sources = [source, other]
    report.claims = [
        Claim(
            question="q",
            statement="verified",
            confidence=ConfidenceLevel.VERIFIED,
            source_ids=[source.source_id, other.source_id],
        ),
        Claim(
            question="q",
            statement="supported",
            confidence=ConfidenceLevel.SUPPORTED,
            source_ids=[source.source_id],
        ),
        Claim(question="q", statement="inferred", confidence=ConfidenceLevel.INFERRED),
        Claim(question="q", statement="assumed", confidence=ConfidenceLevel.ASSUMED),
    ]
    publishable = {c.statement for c in report.publishable_claims()}
    assert publishable == {"verified", "supported"}
    confirm = {c.statement for c in report.needs_confirmation()}
    assert confirm == {"inferred", "assumed"}


# --- engine gather -------------------------------------------------------------


def test_gather_deduplicates_sources():
    hits = [
        SearchHit(url="https://acme.in/about", title="About"),
        SearchHit(url="https://www.acme.in/about/?utm_source=x", title="About dup"),
        SearchHit(url="https://karnataka.gov.in/r", title="Registry"),
    ]
    report = ResearchEngine(FakeProvider(hits)).gather("Acme")
    assert len(report.sources) == 2


def test_gather_ranks_primary_above_aggregator():
    hits = [
        SearchHit(url="https://justdial.com/acme", title="Listing"),
        SearchHit(url="https://karnataka.gov.in/r", title="Registry"),
    ]
    report = ResearchEngine(FakeProvider(hits)).gather("Acme")
    assert report.sources[0].source_type == SourceType.PRIMARY
    assert report.sources[0].authority_score > report.sources[-1].authority_score


def test_gather_raises_when_provider_unavailable():
    """'Backend is down' must never be reported as 'no evidence found'."""
    engine = ResearchEngine(FakeProvider([], available=False))
    with pytest.raises(ProviderUnavailableError):
        engine.gather("Acme")


def test_gather_records_provider_name():
    report = ResearchEngine(FakeProvider([SearchHit(url="https://a.com/1")])).gather("t")
    assert report.provider_used == "fake"


def test_max_sources_is_respected():
    hits = [SearchHit(url=f"https://site{i}.com/p") for i in range(30)]
    report = ResearchEngine(FakeProvider(hits)).gather(
        "t", options=ResearchOptions(max_sources=5, results_per_query=30)
    )
    assert len(report.sources) <= 5


def test_empty_topic_rejected():
    with pytest.raises(ValidationError):
        ResearchReport(topic="   ")


# --- query planning ------------------------------------------------------------


def test_plan_queries_includes_topic_and_questions():
    queries = plan_queries("Acme Construction", ["When founded?", "What services?"])
    assert "Acme Construction" in queries
    assert any("When founded?" in q for q in queries)


def test_plan_queries_deduplicates_and_limits():
    queries = plan_queries("Acme", ["Acme", "Acme"], limit=3)
    assert len(queries) == len({q.lower() for q in queries})
    assert len(queries) <= 3


# --- providers -----------------------------------------------------------------


def test_null_provider_is_honest():
    provider = NullProvider()
    assert provider.available() is False
    with pytest.raises(ProviderUnavailableError):
        provider.search("anything")


def test_build_provider_falls_back_to_null_when_nothing_configured():
    assert isinstance(build_provider(), NullProvider)


def test_local_document_provider_finds_matches(tmp_path: Path):
    (tmp_path / "notes.md").write_text(
        "Acme Construction was registered in Bengaluru in 2001.", encoding="utf-8"
    )
    (tmp_path / "unrelated.md").write_text("Something about penguins.", encoding="utf-8")
    provider = LocalDocumentProvider(tmp_path)
    assert provider.available()
    hits = provider.search("Acme Bengaluru registered")
    assert len(hits) == 1
    assert "Acme" in hits[0].snippet


def test_local_document_provider_unavailable_when_dir_missing(tmp_path: Path):
    provider = LocalDocumentProvider(tmp_path / "nope")
    assert provider.available() is False
    with pytest.raises(ProviderUnavailableError):
        provider.search("x")


def test_build_provider_prefers_local_documents_when_present(tmp_path: Path):
    (tmp_path / "a.md").write_text("content", encoding="utf-8")
    provider = build_provider(local_documents=tmp_path)
    assert isinstance(provider, LocalDocumentProvider)
