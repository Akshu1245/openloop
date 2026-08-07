"""Verification package. Import submodules directly to avoid import cycles."""

from uloop.verify.implementation import classify_changed_files, collect_implementation_evidence

__all__ = [
    "classify_changed_files",
    "collect_implementation_evidence",
    "run_verification",
]


def __getattr__(name: str):
    if name in ("run_verification", "aggregate_ok"):
        from uloop.verify import runners

        return getattr(runners, name)
    raise AttributeError(name)
