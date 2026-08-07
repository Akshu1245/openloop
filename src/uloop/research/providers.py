"""
Pluggable search providers.

Open Loop must work with no mandatory third-party service. The provider
protocol lets the research engine run against:

  - SearXNG (self-hosted metasearch; the recommended default)
  - a local document directory (offline / air-gapped / client-supplied files)
  - a null provider (returns nothing, honestly, rather than pretending)

Providers return raw hits. They never decide what is true -- ranking,
deduplication, and claim confidence are the engine's job.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol, runtime_checkable


@dataclass
class SearchHit:
    url: str
    title: str = ""
    snippet: str = ""
    published_at: str | None = None
    extra: dict = field(default_factory=dict)


class ProviderUnavailableError(RuntimeError):
    """Raised when a provider cannot serve a query.

    Callers must surface this rather than silently returning zero results
    -- 'the search backend is down' and 'there is no evidence' are very
    different findings.
    """


@runtime_checkable
class SearchProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]: ...


class NullProvider:
    """Honest no-op provider. Used when nothing is configured."""

    name = "null"

    def available(self) -> bool:
        return False

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]:
        raise ProviderUnavailableError(
            "No search provider configured. Configure SearXNG "
            "(research.searxng_url) or supply a local document directory."
        )


class SearxngProvider:
    """SearXNG JSON API provider.

    Self-hosted by design: no API key, no third-party data plane, and the
    operator controls which upstream engines are queried.
    """

    name = "searxng"

    def __init__(self, base_url: str, *, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def available(self) -> bool:
        if not self.base_url:
            return False
        try:
            request = urllib.request.Request(
                f"{self.base_url}/", headers={"User-Agent": "open-loop-research/0.1"}
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return 200 <= response.status < 400
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]:
        params = urllib.parse.urlencode({"q": query, "format": "json"})
        url = f"{self.base_url}/search?{params}"
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "open-loop-research/0.1"}
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            raise ProviderUnavailableError(f"SearXNG query failed: {exc}") from exc

        hits: list[SearchHit] = []
        for item in (payload.get("results") or [])[:limit]:
            url_value = item.get("url")
            if not url_value:
                continue
            hits.append(
                SearchHit(
                    url=url_value,
                    title=item.get("title") or "",
                    snippet=item.get("content") or "",
                    published_at=item.get("publishedDate"),
                    extra={"engine": item.get("engine")},
                )
            )
        return hits


class LocalDocumentProvider:
    """Search a directory of client-supplied or cached documents.

    Plain substring matching over text files. Deliberately simple: this
    exists so research works offline and so client-supplied material is
    citable, not to be a search engine.
    """

    name = "local_documents"
    _EXTENSIONS: ClassVar[set[str]] = {".md", ".txt", ".json", ".csv", ".html"}

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def available(self) -> bool:
        return self.root.is_dir()

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]:
        if not self.available():
            raise ProviderUnavailableError(f"local document directory not found: {self.root}")
        terms = [term.lower() for term in query.split() if len(term) > 2]
        hits: list[SearchHit] = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self._EXTENSIONS:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lowered = text.lower()
            matches = sum(1 for term in terms if term in lowered)
            if not matches:
                continue
            index = min((lowered.find(t) for t in terms if lowered.find(t) >= 0), default=0)
            snippet = text[max(0, index - 100) : index + 300].strip()
            hits.append(
                SearchHit(
                    url=path.as_uri(),
                    title=path.name,
                    snippet=snippet,
                    extra={"match_count": matches},
                )
            )
        hits.sort(key=lambda hit: hit.extra.get("match_count", 0), reverse=True)
        return hits[:limit]


def build_provider(
    *, searxng_url: str | None = None, local_documents: Path | None = None
) -> SearchProvider:
    """Pick the best available provider. Never silently returns a
    provider that cannot actually serve queries."""
    if searxng_url:
        provider = SearxngProvider(searxng_url)
        if provider.available():
            return provider
    if local_documents:
        local = LocalDocumentProvider(local_documents)
        if local.available():
            return local
    return NullProvider()
