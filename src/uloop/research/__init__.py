"""Source-grounded research subsystem."""

from uloop.research.engine import ResearchEngine, ResearchOptions, plan_queries
from uloop.research.models import (
    Claim,
    ConfidenceLevel,
    ConflictNote,
    ResearchReport,
    Source,
    SourceType,
)
from uloop.research.providers import (
    LocalDocumentProvider,
    NullProvider,
    ProviderUnavailableError,
    SearchHit,
    SearxngProvider,
    build_provider,
)

__all__ = [
    "Claim",
    "ConfidenceLevel",
    "ConflictNote",
    "LocalDocumentProvider",
    "NullProvider",
    "ProviderUnavailableError",
    "ResearchEngine",
    "ResearchOptions",
    "ResearchReport",
    "SearchHit",
    "SearxngProvider",
    "Source",
    "SourceType",
    "build_provider",
    "plan_queries",
]
