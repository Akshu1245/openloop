"""Answer-Engine Optimization (AEO) auditing."""

from uloop.aeo.engine import AeoOptions, audit_aeo, is_question, is_self_contained
from uloop.aeo.models import (
    AeoCheckResult,
    AeoCheckStatus,
    AeoFinding,
    AeoReport,
    AeoSeverity,
    PageAeoAudit,
    QuestionBlock,
)

__all__ = [
    "AeoCheckResult",
    "AeoCheckStatus",
    "AeoFinding",
    "AeoOptions",
    "AeoReport",
    "AeoSeverity",
    "PageAeoAudit",
    "QuestionBlock",
    "audit_aeo",
    "is_question",
    "is_self_contained",
]
