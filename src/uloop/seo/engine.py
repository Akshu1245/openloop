"""
SEO audit engine.

Runs concrete, checkable rules over static build output. Every check
either passes, fails with specific findings, or is explicitly SKIPPED —
a check that cannot run is never counted as a pass.

Scope boundary: this audits what is verifiable from the files on disk.
Anything that genuinely requires a live URL (real crawl behaviour, actual
Core Web Vitals, index status) is reported as SKIPPED with the reason,
not estimated and presented as fact.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from uloop.seo.models import (
    CheckResult,
    CheckStatus,
    Finding,
    PageAudit,
    SeoReport,
    Severity,
)
from uloop.seo.parser import parse_page

TITLE_MAX = 60
TITLE_MIN = 15
DESCRIPTION_MAX = 155
DESCRIPTION_MIN = 50
THIN_CONTENT_WORDS = 150


@dataclass
class SeoOptions:
    title_max: int = TITLE_MAX
    description_max: int = DESCRIPTION_MAX
    thin_content_words: int = THIN_CONTENT_WORDS
    expect_local_business: bool = False


def _finding(
    check: str, severity: Severity, location: str, message: str, remediation: str, evidence: str | None = None
) -> Finding:
    return Finding(
        check=check,
        severity=severity,
        location=location,
        message=message,
        remediation=remediation,
        evidence=evidence,
    )


def check_titles(pages: list[PageAudit], options: SeoOptions) -> CheckResult:
    findings: list[Finding] = []
    seen: dict[str, str] = {}
    for page in pages:
        if not page.title:
            findings.append(
                _finding(
                    "titles", Severity.CRITICAL, page.path,
                    "Page has no <title>.",
                    "Add a unique, descriptive <title> under 60 characters.",
                )
            )
            continue
        if len(page.title) > options.title_max:
            findings.append(
                _finding(
                    "titles", Severity.MEDIUM, page.path,
                    f"Title is {len(page.title)} characters; may be truncated in results.",
                    f"Shorten the title to under {options.title_max} characters.",
                    evidence=page.title,
                )
            )
        if len(page.title) < TITLE_MIN:
            findings.append(
                _finding(
                    "titles", Severity.MEDIUM, page.path,
                    f"Title is only {len(page.title)} characters.",
                    "Write a more descriptive title that names the page and the business.",
                    evidence=page.title,
                )
            )
        if page.title in seen:
            findings.append(
                _finding(
                    "titles", Severity.HIGH, page.path,
                    f"Duplicate title, also used by {seen[page.title]}.",
                    "Give every page a unique title.",
                    evidence=page.title,
                )
            )
        else:
            seen[page.title] = page.path
    return CheckResult(
        name="titles",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_meta_descriptions(pages: list[PageAudit], options: SeoOptions) -> CheckResult:
    findings: list[Finding] = []
    seen: dict[str, str] = {}
    for page in pages:
        if not page.meta_description:
            findings.append(
                _finding(
                    "meta_descriptions", Severity.HIGH, page.path,
                    "Page has no meta description.",
                    "Add a unique description of 50-155 characters summarizing the page.",
                )
            )
            continue
        length = len(page.meta_description)
        if length > options.description_max:
            findings.append(
                _finding(
                    "meta_descriptions", Severity.LOW, page.path,
                    f"Meta description is {length} characters; likely truncated.",
                    f"Shorten to under {options.description_max} characters.",
                )
            )
        elif length < DESCRIPTION_MIN:
            findings.append(
                _finding(
                    "meta_descriptions", Severity.LOW, page.path,
                    f"Meta description is only {length} characters.",
                    "Expand it to describe the page's value and primary action.",
                )
            )
        if page.meta_description in seen:
            findings.append(
                _finding(
                    "meta_descriptions", Severity.MEDIUM, page.path,
                    f"Duplicate meta description, also used by {seen[page.meta_description]}.",
                    "Write a unique description per page.",
                )
            )
        else:
            seen[page.meta_description] = page.path
    return CheckResult(
        name="meta_descriptions",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_headings(pages: list[PageAudit]) -> CheckResult:
    findings: list[Finding] = []
    for page in pages:
        if len(page.h1s) == 0:
            findings.append(
                _finding(
                    "headings", Severity.HIGH, page.path,
                    "Page has no <h1>.",
                    "Add exactly one <h1> describing the page's subject.",
                )
            )
        elif len(page.h1s) > 1:
            findings.append(
                _finding(
                    "headings", Severity.MEDIUM, page.path,
                    f"Page has {len(page.h1s)} <h1> elements.",
                    "Use exactly one <h1>; demote the others to <h2>.",
                    evidence="; ".join(page.h1s[:3]),
                )
            )
        previous = 0
        for level in page.heading_levels:
            if previous and level > previous + 1:
                findings.append(
                    _finding(
                        "headings", Severity.LOW, page.path,
                        f"Heading level jumps from h{previous} to h{level}.",
                        "Do not skip heading levels; they define document structure.",
                    )
                )
                break
            previous = level
    return CheckResult(
        name="headings",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_images(pages: list[PageAudit]) -> CheckResult:
    findings: list[Finding] = []
    for page in pages:
        if page.images_missing_alt:
            findings.append(
                _finding(
                    "images", Severity.HIGH, page.path,
                    f"{page.images_missing_alt} of {page.images_total} images have no alt attribute.",
                    "Add meaningful alt text; use alt=\"\" only for purely decorative images.",
                )
            )
    return CheckResult(
        name="images",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_canonical(pages: list[PageAudit]) -> CheckResult:
    findings: list[Finding] = []
    for page in pages:
        if not page.canonical:
            findings.append(
                _finding(
                    "canonical", Severity.MEDIUM, page.path,
                    "Page has no canonical URL.",
                    "Add <link rel=\"canonical\" href=\"...\"> pointing at the preferred URL.",
                )
            )
    return CheckResult(
        name="canonical",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_indexability(pages: list[PageAudit]) -> CheckResult:
    """An accidental noindex is the highest-impact SEO defect there is."""
    findings: list[Finding] = []
    for page in pages:
        robots = (page.robots_meta or "").lower()
        if "noindex" in robots:
            findings.append(
                _finding(
                    "indexability", Severity.CRITICAL, page.path,
                    "Page is marked noindex and will be excluded from search results.",
                    "Remove noindex unless this page is intentionally private.",
                    evidence=page.robots_meta,
                )
            )
        if "nofollow" in robots:
            findings.append(
                _finding(
                    "indexability", Severity.MEDIUM, page.path,
                    "Page is marked nofollow; link equity will not pass.",
                    "Remove nofollow unless intentional.",
                    evidence=page.robots_meta,
                )
            )
    return CheckResult(
        name="indexability",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_structured_data(pages: list[PageAudit], options: SeoOptions) -> CheckResult:
    findings: list[Finding] = []
    all_types: set[str] = set()
    for page in pages:
        if "__invalid__" in page.structured_data_types:
            findings.append(
                _finding(
                    "structured_data", Severity.HIGH, page.path,
                    "A JSON-LD block contains invalid JSON and will be ignored.",
                    "Fix the JSON syntax in the ld+json script block.",
                )
            )
        all_types.update(t for t in page.structured_data_types if t != "__invalid__")
    if options.expect_local_business and "LocalBusiness" not in all_types:
        local_types = {t for t in all_types if "Business" in t or t in {"Organization"}}
        if not local_types:
            findings.append(
                _finding(
                    "structured_data", Severity.MEDIUM, "site",
                    "No LocalBusiness/Organization structured data found.",
                    "Add LocalBusiness JSON-LD with name, address, phone, and hours "
                    "matching the visible page content.",
                )
            )
    return CheckResult(
        name="structured_data",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_open_graph(pages: list[PageAudit]) -> CheckResult:
    findings: list[Finding] = []
    for page in pages:
        missing = [key for key in ("og:title", "og:description") if key not in page.open_graph]
        if missing:
            findings.append(
                _finding(
                    "open_graph", Severity.LOW, page.path,
                    f"Missing Open Graph tags: {', '.join(missing)}.",
                    "Add og:title, og:description, and og:image for link sharing.",
                )
            )
    return CheckResult(
        name="open_graph",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_internal_links(pages: list[PageAudit], root: Path) -> CheckResult:
    """Detect broken internal links and orphan pages using files on disk."""
    findings: list[Finding] = []
    page_paths = {page.path for page in pages}
    linked: set[str] = set()

    for page in pages:
        base = Path(page.path).parent
        for href in page.internal_links:
            target = href.split("#", 1)[0].split("?", 1)[0]
            if not target:
                continue
            candidate = (
                target.lstrip("/") if target.startswith("/") else (base / target).as_posix()
            )
            candidate = candidate.removeprefix("./")
            resolved = candidate
            if candidate.endswith("/") or "." not in Path(candidate).name:
                resolved = (Path(candidate) / "index.html").as_posix()
            linked.add(resolved)
            if resolved not in page_paths and not (root / candidate).exists():
                findings.append(
                    _finding(
                        "internal_links", Severity.HIGH, page.path,
                        f"Broken internal link to '{href}'.",
                        "Fix or remove the link; the target does not exist in the build output.",
                    )
                )

    home_candidates = {"index.html", "home.html"}
    for page in pages:
        if page.path in home_candidates:
            continue
        if page.path not in linked:
            findings.append(
                _finding(
                    "internal_links", Severity.MEDIUM, page.path,
                    "Orphan page: no other page links to it.",
                    "Add an internal link from navigation or a relevant page.",
                )
            )
    return CheckResult(
        name="internal_links",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_thin_content(pages: list[PageAudit], options: SeoOptions) -> CheckResult:
    findings: list[Finding] = []
    for page in pages:
        if page.word_count < options.thin_content_words:
            findings.append(
                _finding(
                    "thin_content", Severity.MEDIUM, page.path,
                    f"Page has only {page.word_count} words of visible text.",
                    "Expand with content genuinely useful to the reader; do not pad.",
                )
            )
    return CheckResult(
        name="thin_content",
        status=CheckStatus.FAIL if findings else CheckStatus.PASS,
        findings=findings,
    )


def check_sitemap_and_robots(root: Path, pages: list[PageAudit]) -> tuple[CheckResult, bool, bool]:
    findings: list[Finding] = []
    sitemap = root / "sitemap.xml"
    robots = root / "robots.txt"
    has_sitemap = sitemap.is_file()
    has_robots = robots.is_file()

    if not has_sitemap:
        findings.append(
            _finding(
                "sitemap_robots", Severity.MEDIUM, "sitemap.xml",
                "No sitemap.xml found in the build output.",
                "Generate a sitemap.xml listing every indexable page.",
            )
        )
    else:
        content = sitemap.read_text(encoding="utf-8", errors="replace")
        listed = content.count("<loc>")
        if listed < len(pages):
            findings.append(
                _finding(
                    "sitemap_robots", Severity.LOW, "sitemap.xml",
                    f"Sitemap lists {listed} URLs but {len(pages)} pages were found.",
                    "Ensure every indexable page appears in the sitemap.",
                )
            )

    if not has_robots:
        findings.append(
            _finding(
                "sitemap_robots", Severity.LOW, "robots.txt",
                "No robots.txt found.",
                "Add robots.txt, including a Sitemap: directive.",
            )
        )
    else:
        content = robots.read_text(encoding="utf-8", errors="replace")
        lowered = content.lower()
        if "disallow: /" in lowered and "disallow: /\n" in lowered + "\n":
            findings.append(
                _finding(
                    "sitemap_robots", Severity.CRITICAL, "robots.txt",
                    "robots.txt disallows the entire site.",
                    "Remove the site-wide Disallow: / rule before launch.",
                    evidence=content[:200],
                )
            )
        if "sitemap:" not in lowered and has_sitemap:
            findings.append(
                _finding(
                    "sitemap_robots", Severity.LOW, "robots.txt",
                    "robots.txt does not reference the sitemap.",
                    "Add a 'Sitemap: <absolute-url>' line.",
                )
            )

    return (
        CheckResult(
            name="sitemap_robots",
            status=CheckStatus.FAIL if findings else CheckStatus.PASS,
            findings=findings,
        ),
        has_sitemap,
        has_robots,
    )


def _live_only_checks() -> list[CheckResult]:
    """Checks that genuinely require a live URL. Reported as SKIPPED with
    a reason rather than estimated — an estimated Core Web Vitals score
    presented as measurement would be a fabrication."""
    return [
        CheckResult(
            name="core_web_vitals",
            status=CheckStatus.SKIPPED,
            skipped_reason="Requires a live URL and a real browser run (e.g. Lighthouse). "
            "Not measurable from static files.",
        ),
        CheckResult(
            name="index_status",
            status=CheckStatus.SKIPPED,
            skipped_reason="Requires Search Console or a live crawl; cannot be determined offline.",
        ),
        CheckResult(
            name="redirect_chains",
            status=CheckStatus.SKIPPED,
            skipped_reason="Requires live HTTP responses; static files carry no redirect information.",
        ),
    ]


def audit_site(root: Path, *, options: SeoOptions | None = None) -> SeoReport:
    """Audit a directory of built HTML."""
    options = options or SeoOptions()
    root = Path(root)
    report = SeoReport(root=str(root))

    if not root.is_dir():
        report.checks.append(
            CheckResult(
                name="site_discovery",
                status=CheckStatus.SKIPPED,
                skipped_reason=f"Build directory not found: {root}",
            )
        )
        return report

    html_files = sorted(p for p in root.rglob("*.html") if p.is_file())
    if not html_files:
        report.checks.append(
            CheckResult(
                name="site_discovery",
                status=CheckStatus.SKIPPED,
                skipped_reason=f"No .html files found under {root}",
            )
        )
        return report

    report.pages = [parse_page(path, root) for path in html_files]
    pages = report.pages

    sitemap_check, has_sitemap, has_robots = check_sitemap_and_robots(root, pages)
    report.has_sitemap = has_sitemap
    report.has_robots = has_robots

    report.checks = [
        check_titles(pages, options),
        check_meta_descriptions(pages, options),
        check_headings(pages),
        check_images(pages),
        check_canonical(pages),
        check_indexability(pages),
        check_structured_data(pages, options),
        check_open_graph(pages),
        check_internal_links(pages, root),
        check_thin_content(pages, options),
        sitemap_check,
        *_live_only_checks(),
    ]
    return report
