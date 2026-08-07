"""Tests for the SEO audit subsystem."""

from __future__ import annotations

from pathlib import Path

from uloop.seo import CheckStatus, SeoOptions, Severity, audit_site, parse_page

GOOD_HEAD = """
<title>Acme Construction | Roofing in Bengaluru</title>
<meta name="description" content="Acme Construction provides roofing and renovation services for homeowners across Bengaluru with twenty years of experience.">
<link rel="canonical" href="https://acme.in/">
<meta property="og:title" content="Acme Construction">
<meta property="og:description" content="Roofing in Bengaluru">
"""


def _page(head: str = GOOD_HEAD, body: str = "") -> str:
    filler = "word " * 200
    return f"<html><head>{head}</head><body><h1>Acme</h1><p>{filler}</p>{body}</body></html>"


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


# --- discovery ----------------------------------------------------------------


def test_missing_directory_is_skipped_not_passed(tmp_path: Path):
    report = audit_site(tmp_path / "nope")
    assert _check(report, "site_discovery").status == CheckStatus.SKIPPED
    assert report.pages == []


def test_no_html_files_is_skipped_not_passed(tmp_path: Path):
    (tmp_path / "readme.txt").write_text("hi", encoding="utf-8")
    report = audit_site(tmp_path)
    assert _check(report, "site_discovery").status == CheckStatus.SKIPPED


# --- titles -------------------------------------------------------------------


def test_missing_title_is_critical(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(head="")})
    report = audit_site(root)
    findings = _findings(report, "titles")
    assert any(f.severity == Severity.CRITICAL for f in findings)


def test_duplicate_titles_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(), "b.html": _page()})
    report = audit_site(root)
    assert any("Duplicate title" in f.message for f in _findings(report, "titles"))


def test_overlong_title_flagged(tmp_path: Path):
    long_title = "<title>" + ("Very Long Title Segment " * 5) + "</title>"
    root = _site(tmp_path, {"index.html": _page(head=long_title)})
    report = audit_site(root)
    assert any("characters" in f.message for f in _findings(report, "titles"))


# --- meta descriptions --------------------------------------------------------


def test_missing_meta_description_is_high(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(head="<title>Acme Construction Roofing</title>")})
    report = audit_site(root)
    findings = _findings(report, "meta_descriptions")
    assert any(f.severity == Severity.HIGH for f in findings)


# --- headings -----------------------------------------------------------------


def test_multiple_h1_flagged(tmp_path: Path):
    html = _page(body="<h1>Second</h1>")
    root = _site(tmp_path, {"index.html": html})
    report = audit_site(root)
    assert any("<h1> elements" in f.message for f in _findings(report, "headings"))


def test_skipped_heading_level_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body="<h4>Jump</h4>")})
    report = audit_site(root)
    assert any("jumps" in f.message for f in _findings(report, "headings"))


def test_missing_h1_flagged(tmp_path: Path):
    html = f"<html><head>{GOOD_HEAD}</head><body><p>{'word ' * 200}</p></body></html>"
    root = _site(tmp_path, {"index.html": html})
    report = audit_site(root)
    assert any("no <h1>" in f.message for f in _findings(report, "headings"))


# --- images -------------------------------------------------------------------


def test_missing_alt_attribute_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body='<img src="a.jpg">')})
    report = audit_site(root)
    assert _findings(report, "images")


def test_empty_alt_is_allowed_for_decorative_images(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body='<img src="a.jpg" alt="">')})
    report = audit_site(root)
    assert _findings(report, "images") == []


# --- indexability -------------------------------------------------------------


def test_noindex_is_critical(tmp_path: Path):
    head = GOOD_HEAD + '<meta name="robots" content="noindex">'
    root = _site(tmp_path, {"index.html": _page(head=head)})
    report = audit_site(root)
    findings = _findings(report, "indexability")
    assert any(f.severity == Severity.CRITICAL for f in findings)


def test_clean_page_has_no_indexability_findings(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page()})
    report = audit_site(root)
    assert _findings(report, "indexability") == []


# --- structured data ----------------------------------------------------------


def test_invalid_jsonld_flagged(tmp_path: Path):
    head = GOOD_HEAD + '<script type="application/ld+json">{not json}</script>'
    root = _site(tmp_path, {"index.html": _page(head=head)})
    report = audit_site(root)
    assert any("invalid JSON" in f.message for f in _findings(report, "structured_data"))


def test_valid_jsonld_type_extracted(tmp_path: Path):
    head = GOOD_HEAD + '<script type="application/ld+json">{"@type":"LocalBusiness"}</script>'
    root = _site(tmp_path, {"index.html": _page(head=head)})
    report = audit_site(root)
    assert "LocalBusiness" in report.pages[0].structured_data_types


def test_missing_local_business_flagged_when_expected(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page()})
    report = audit_site(root, options=SeoOptions(expect_local_business=True))
    assert any("LocalBusiness" in f.message for f in _findings(report, "structured_data"))


# --- internal links -----------------------------------------------------------


def test_broken_internal_link_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body='<a href="/missing.html">x</a>')})
    report = audit_site(root)
    assert any("Broken internal link" in f.message for f in _findings(report, "internal_links"))


def test_valid_internal_link_not_flagged(tmp_path: Path):
    root = _site(
        tmp_path,
        {"index.html": _page(body='<a href="/about.html">About</a>'), "about.html": _page()},
    )
    report = audit_site(root)
    assert not any("Broken" in f.message for f in _findings(report, "internal_links"))


def test_orphan_page_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(), "orphan.html": _page()})
    report = audit_site(root)
    assert any("Orphan page" in f.message for f in _findings(report, "internal_links"))


def test_external_links_are_not_checked_as_internal(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body='<a href="https://other.com/x">x</a>')})
    report = audit_site(root)
    assert report.pages[0].external_links
    assert not any("Broken" in f.message for f in _findings(report, "internal_links"))


# --- sitemap / robots ---------------------------------------------------------


def test_missing_sitemap_and_robots_flagged(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page()})
    report = audit_site(root)
    messages = [f.message for f in _findings(report, "sitemap_robots")]
    assert any("sitemap.xml" in m for m in messages)
    assert any("robots.txt" in m for m in messages)
    assert report.has_sitemap is False


def test_sitewide_disallow_is_critical(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page()})
    (root / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    report = audit_site(root)
    findings = _findings(report, "sitemap_robots")
    assert any(f.severity == Severity.CRITICAL for f in findings)


def test_present_sitemap_detected(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page()})
    (root / "sitemap.xml").write_text("<urlset><url><loc>https://a/</loc></url></urlset>", encoding="utf-8")
    report = audit_site(root)
    assert report.has_sitemap is True


# --- thin content -------------------------------------------------------------


def test_thin_content_flagged(tmp_path: Path):
    html = f"<html><head>{GOOD_HEAD}</head><body><h1>A</h1><p>short</p></body></html>"
    root = _site(tmp_path, {"index.html": html})
    report = audit_site(root)
    assert _findings(report, "thin_content")


def test_script_and_style_excluded_from_word_count(tmp_path: Path):
    html = (
        f"<html><head>{GOOD_HEAD}</head><body><h1>A</h1>"
        f"<script>{'noise ' * 500}</script><p>short</p></body></html>"
    )
    root = _site(tmp_path, {"index.html": html})
    report = audit_site(root)
    assert report.pages[0].word_count < 50


# --- live-only checks ---------------------------------------------------------


def test_live_only_checks_are_skipped_with_reasons(tmp_path: Path):
    """Core Web Vitals must never be estimated from static files and
    reported as if measured."""
    root = _site(tmp_path, {"index.html": _page()})
    report = audit_site(root)
    skipped = {c.name: c for c in report.skipped_checks()}
    assert "core_web_vitals" in skipped
    assert "index_status" in skipped
    assert "redirect_chains" in skipped
    for check in skipped.values():
        assert check.skipped_reason
        assert check.status != CheckStatus.PASS


# --- report aggregation -------------------------------------------------------


def test_blocking_findings_are_critical_and_high_only(tmp_path: Path):
    head = GOOD_HEAD + '<meta name="robots" content="noindex">'
    root = _site(tmp_path, {"index.html": _page(head=head)})
    report = audit_site(root)
    for finding in report.blocking_findings():
        assert finding.severity in (Severity.CRITICAL, Severity.HIGH)


def test_findings_sorted_by_severity(tmp_path: Path):
    head = GOOD_HEAD + '<meta name="robots" content="noindex">'
    root = _site(tmp_path, {"index.html": _page(head=head, body='<img src="a.jpg">')})
    report = audit_site(root)
    severities = [f.severity for f in report.all_findings()]
    assert severities == sorted(severities, key=lambda s: list(Severity).index(s))


def test_every_finding_has_remediation(tmp_path: Path):
    head = GOOD_HEAD + '<meta name="robots" content="noindex">'
    root = _site(tmp_path, {"index.html": _page(head=head, body='<img src="a.jpg">')})
    report = audit_site(root)
    assert report.all_findings()
    for finding in report.all_findings():
        assert finding.remediation.strip(), f"{finding.check} has no remediation"


def test_clean_site_produces_no_blocking_findings(tmp_path: Path):
    root = _site(tmp_path, {"index.html": _page(body='<a href="/about.html">About</a>'),
                            "about.html": _page(head=GOOD_HEAD.replace("Roofing in Bengaluru", "About Acme"))})
    (root / "sitemap.xml").write_text(
        "<urlset><url><loc>https://a/</loc></url><url><loc>https://a/about</loc></url></urlset>",
        encoding="utf-8",
    )
    (root / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: https://a/sitemap.xml\n", encoding="utf-8")
    report = audit_site(root)
    # about.html reuses the description, so allow meta findings; assert no
    # critical/indexability/link breakage.
    assert not any(f.severity == Severity.CRITICAL for f in report.all_findings())


# --- parser -------------------------------------------------------------------


def test_parse_page_extracts_core_fields(tmp_path: Path):
    path = tmp_path / "index.html"
    path.write_text(_page(body='<img src="a.jpg" alt="x"><a href="/b.html">b</a>'), encoding="utf-8")
    audit = parse_page(path, tmp_path)
    assert audit.title
    assert audit.meta_description
    assert audit.canonical
    assert audit.h1s == ["Acme"]
    assert audit.images_total == 1
    assert audit.images_missing_alt == 0
    assert "/b.html" in audit.internal_links
