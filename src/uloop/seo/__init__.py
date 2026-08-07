"""Technical and on-page SEO auditing over static build output."""

from uloop.seo.engine import SeoOptions, audit_site
from uloop.seo.models import (
    CheckResult,
    CheckStatus,
    Finding,
    PageAudit,
    SeoReport,
    Severity,
)
from uloop.seo.parser import parse_page

__all__ = [
    "CheckResult",
    "CheckStatus",
    "Finding",
    "PageAudit",
    "SeoOptions",
    "SeoReport",
    "Severity",
    "audit_site",
    "parse_page",
]
