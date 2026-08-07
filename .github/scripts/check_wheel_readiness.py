"""Verify readiness scoring from an installed wheel (no src/ checkout).

Run with the interpreter of a venv that has the built wheel installed, from a
working directory outside the repository:

    /tmp/wheelenv/bin/python .github/scripts/check_wheel_readiness.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from uloop.readiness.score import CATEGORY_WEIGHTS, compute_readiness


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        report = compute_readiness(Path(tmp))

    assert set(report.categories) == set(CATEGORY_WEIGHTS), report.categories
    for name, value in report.categories.items():
        assert 0 <= value <= CATEGORY_WEIGHTS[name], (name, value)
    assert 0 <= report.score <= 100, report.score

    # Real, shipped features must not read as absent just because the
    # repository's src/ tree does not exist in a wheel install.
    for feature in ("resume", "parallel_engine", "multi_agent"):
        assert report.categories[feature] == 5, (feature, report.categories)

    print(f"wheel readiness OK: {report.score} ({report.safe_autonomy})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
