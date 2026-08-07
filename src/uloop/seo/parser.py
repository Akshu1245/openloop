"""
HTML extraction for SEO auditing.

Uses stdlib `html.parser` so the audit has no mandatory third-party
dependency and runs on any static build output, offline.
"""

from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

from uloop.seo.models import PageAudit

_VOID_TEXT_TAGS = {"script", "style", "noscript", "template"}


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.meta_description: str | None = None
        self.canonical: str | None = None
        self.robots_meta: str | None = None
        self.h1s: list[str] = []
        self.heading_levels: list[int] = []
        self.images_total = 0
        self.images_missing_alt = 0
        self.links: list[str] = []
        self.open_graph: dict[str, str] = {}
        self.jsonld_blocks: list[str] = []
        self.text_parts: list[str] = []

        self._in_title = False
        self._in_heading: int | None = None
        self._heading_buffer: list[str] = []
        self._in_jsonld = False
        self._jsonld_buffer: list[str] = []
        self._suppress_text = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag in _VOID_TEXT_TAGS:
            self._suppress_text += 1
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            name = attr.get("name", "").lower()
            prop = attr.get("property", "").lower()
            content = attr.get("content", "")
            if name == "description":
                self.meta_description = content
            elif name == "robots":
                self.robots_meta = content
            elif prop.startswith("og:") or name.startswith("twitter:"):
                self.open_graph[prop or name] = content
        elif tag == "link" and attr.get("rel", "").lower() == "canonical":
            self.canonical = attr.get("href", "")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(tag[1])
            self.heading_levels.append(level)
            self._in_heading = level
            self._heading_buffer = []
        elif tag == "img":
            self.images_total += 1
            # A present-but-empty alt is valid for decorative images; a
            # missing alt attribute is the actual defect.
            if "alt" not in attr:
                self.images_missing_alt += 1
        elif tag == "a":
            href = attr.get("href", "").strip()
            if href:
                self.links.append(href)
        elif tag == "script" and attr.get("type", "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._jsonld_buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TEXT_TAGS and self._suppress_text > 0:
            self._suppress_text -= 1
        if tag == "title":
            self._in_title = False
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and self._in_heading is not None:
            text = " ".join("".join(self._heading_buffer).split())
            if self._in_heading == 1:
                self.h1s.append(text)
            self._in_heading = None
            self._heading_buffer = []
        elif tag == "script" and self._in_jsonld:
            self.jsonld_blocks.append("".join(self._jsonld_buffer))
            self._in_jsonld = False
            self._jsonld_buffer = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title = (self.title or "") + data.strip()
        if self._in_heading is not None:
            self._heading_buffer.append(data)
        if self._in_jsonld:
            self._jsonld_buffer.append(data)
        if self._suppress_text == 0:
            self.text_parts.append(data)


def _structured_data_types(blocks: list[str]) -> list[str]:
    """Extract @type values from JSON-LD. Malformed JSON yields the
    sentinel '__invalid__' so the auditor can flag it rather than
    silently ignore a broken block."""
    types: list[str] = []
    for block in blocks:
        text = block.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            types.append("__invalid__")
            continue
        for node in payload if isinstance(payload, list) else [payload]:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            nodes = graph if isinstance(graph, list) else [node]
            for item in nodes:
                if not isinstance(item, dict):
                    continue
                value = item.get("@type")
                if isinstance(value, str):
                    types.append(value)
                elif isinstance(value, list):
                    types.extend(v for v in value if isinstance(v, str))
    return types


def parse_page(path: Path, root: Path) -> PageAudit:
    """Parse one HTML file into a PageAudit."""
    html = path.read_text(encoding="utf-8", errors="replace")
    parser = _PageParser()
    parser.feed(html)
    parser.close()

    internal: list[str] = []
    external: list[str] = []
    for href in parser.links:
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        if urlparse(href).netloc:
            external.append(href)
        else:
            internal.append(href)

    text = " ".join(" ".join(parser.text_parts).split())

    try:
        rel_path = path.relative_to(root).as_posix()
    except ValueError:
        rel_path = path.name

    return PageAudit(
        path=rel_path,
        title=(parser.title or "").strip() or None,
        meta_description=(parser.meta_description or "").strip() or None,
        canonical=(parser.canonical or "").strip() or None,
        h1s=parser.h1s,
        heading_levels=parser.heading_levels,
        images_total=parser.images_total,
        images_missing_alt=parser.images_missing_alt,
        internal_links=internal,
        external_links=external,
        structured_data_types=_structured_data_types(parser.jsonld_blocks),
        open_graph=parser.open_graph,
        robots_meta=parser.robots_meta,
        word_count=len(text.split()),
    )
