"""
Research data models.

Design principle carried from the research_agent role definition: a claim
without a source is not evidence. Every Claim must carry at least one
Source reference, and every Claim is explicitly typed as verified,
inferred, or assumed so downstream agents (content, SEO, AEO) can tell
what they are allowed to publish as fact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


def now_utc() -> datetime:
    return datetime.now(UTC)


def research_id() -> str:
    return f"res_{uuid4().hex[:12]}"


class ConfidenceLevel(str, Enum):
    """How a claim may be used downstream."""

    VERIFIED = "verified"  # corroborated by >=2 independent sources
    SUPPORTED = "supported"  # exactly one source
    INFERRED = "inferred"  # reasoned from sources, not directly stated
    ASSUMED = "assumed"  # needs client/human confirmation before publishing


class SourceType(str, Enum):
    PRIMARY = "primary"  # the subject's own site, official registry, standards body
    SECONDARY = "secondary"  # reporting, analysis, reference works
    AGGREGATOR = "aggregator"  # directories, listicles, scraped content
    UNKNOWN = "unknown"


# Domain suffixes / hosts that generally indicate higher authority.
# Deliberately small and boring: this is a transparent heuristic, not a
# claim to know the true quality of a source.
_PRIMARY_HINTS = (".gov", ".gov.in", ".gov.uk", ".mil", ".edu", ".ac.uk", ".ac.in")
_STANDARDS_HINTS = ("w3.org", "ietf.org", "iso.org", "schema.org", "iana.org")
_AGGREGATOR_HINTS = (
    "pinterest.",
    "quora.",
    "medium.com",
    "blogspot.",
    "wordpress.com",
    "justdial.",
    "yellowpages.",
    "sulekha.",
)


def normalize_url(url: str) -> str:
    """Canonicalize a URL for deduplication.

    Lowercases scheme/host, strips 'www.', drops fragments and common
    tracking parameters, and removes a trailing slash. Two URLs that
    normalize identically are treated as the same source.
    """
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    netloc = netloc.removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    tracking = {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "gclid",
        "fbclid",
        "ref",
        "ref_src",
    }
    query_pairs = [
        pair
        for pair in parsed.query.split("&")
        if pair and pair.split("=", 1)[0].lower() not in tracking
    ]
    query = "&".join(sorted(query_pairs))
    return urlunparse((scheme, netloc, path, "", query, ""))


def classify_source_type(url: str, *, subject_domain: str | None = None) -> SourceType:
    """Best-effort source classification. Transparent heuristic, not truth."""
    host = urlparse(url).netloc.lower()
    host = host.removeprefix("www.")
    if not host:
        return SourceType.UNKNOWN
    if subject_domain:
        subject = subject_domain.lower().removeprefix("www.")
        if host == subject or host.endswith("." + subject):
            return SourceType.PRIMARY
    if any(host.endswith(hint) for hint in _PRIMARY_HINTS):
        return SourceType.PRIMARY
    if any(hint in host for hint in _STANDARDS_HINTS):
        return SourceType.PRIMARY
    if any(hint in host for hint in _AGGREGATOR_HINTS):
        return SourceType.AGGREGATOR
    return SourceType.SECONDARY


class Source(BaseModel):
    source_id: str = Field(default_factory=lambda: f"src_{uuid4().hex[:10]}")
    url: str
    normalized_url: str = ""
    title: str = ""
    snippet: str = ""
    source_type: SourceType = SourceType.UNKNOWN
    published_at: str | None = None
    accessed_at: datetime = Field(default_factory=now_utc)
    provider: str = "unknown"
    authority_score: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def fill_normalized(self) -> Source:
        if not self.normalized_url:
            self.normalized_url = normalize_url(self.url)
        return self


class Claim(BaseModel):
    claim_id: str = Field(default_factory=lambda: f"clm_{uuid4().hex[:10]}")
    question: str
    statement: str
    confidence: ConfidenceLevel
    source_ids: list[str] = Field(default_factory=list)
    note: str | None = None

    @model_validator(mode="after")
    def enforce_citation_rules(self) -> Claim:
        """A claim presented as fact must cite sources.

        ASSUMED claims are the only kind allowed to have no source --
        they exist precisely to record 'we need a human to confirm this'
        without laundering it into evidence.
        """
        if self.confidence in (ConfidenceLevel.VERIFIED, ConfidenceLevel.SUPPORTED) and not self.source_ids:
            raise ValueError(
                f"claim '{self.statement[:60]}' is marked {self.confidence.value} but cites no source"
            )
        if self.confidence == ConfidenceLevel.VERIFIED and len(self.source_ids) < 2:
            raise ValueError(
                "VERIFIED requires corroboration from at least two independent sources; "
                "use SUPPORTED for a single-source claim"
            )
        return self


class ConflictNote(BaseModel):
    """Two sources disagree. Recorded, never silently resolved."""

    question: str
    positions: list[str]
    source_ids: list[str]
    assessment: str | None = None


class ResearchReport(BaseModel):
    report_id: str = Field(default_factory=research_id)
    topic: str
    questions: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    conflicts: list[ConflictNote] = Field(default_factory=list)
    unanswered: list[str] = Field(default_factory=list)
    provider_used: str = "none"
    created_at: datetime = Field(default_factory=now_utc)

    @field_validator("topic")
    @classmethod
    def topic_not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("research topic must not be empty")
        return value.strip()

    def source_by_id(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.source_id == source_id), None)

    def publishable_claims(self) -> list[Claim]:
        """Claims content/SEO/AEO agents may state as fact.

        Deliberately excludes INFERRED and ASSUMED: those must be
        surfaced to a human as [CLIENT TO CONFIRM] rather than published.
        """
        return [
            claim
            for claim in self.claims
            if claim.confidence in (ConfidenceLevel.VERIFIED, ConfidenceLevel.SUPPORTED)
        ]

    def needs_confirmation(self) -> list[Claim]:
        return [
            claim
            for claim in self.claims
            if claim.confidence in (ConfidenceLevel.INFERRED, ConfidenceLevel.ASSUMED)
        ]
