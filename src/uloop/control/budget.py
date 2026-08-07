"""Budget and progress guards."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from uloop.config import BudgetConfig
from uloop.models import ProgressSnapshot


@dataclass
class BudgetGuard:
    config: BudgetConfig
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    iterations: int = 0
    cost_usd: float | None = None
    cost_source: str = "unavailable"
    tokens_in: int = 0
    tokens_out: int = 0

    def record_host_usage(
        self,
        *,
        tokens_in: int | None,
        tokens_out: int | None,
        cost_usd: float | None,
        cost_source: str,
    ) -> None:
        if tokens_in:
            self.tokens_in += tokens_in
        if tokens_out:
            self.tokens_out += tokens_out
        if cost_usd is not None and cost_source == "exact":
            self.cost_usd = (self.cost_usd or 0.0) + cost_usd
            self.cost_source = "exact"
        elif cost_usd is not None and self.cost_source != "exact":
            self.cost_usd = (self.cost_usd or 0.0) + cost_usd
            self.cost_source = "estimated"

    def tick_iteration(self) -> None:
        self.iterations += 1

    def check(self, progress: ProgressSnapshot | None = None) -> str | None:
        if self.iterations >= self.config.max_iterations:
            return "budget_exceeded:max_iterations"
        elapsed_min = (datetime.now(UTC) - self.started_at).total_seconds() / 60.0
        if elapsed_min >= self.config.max_duration_minutes:
            return "budget_exceeded:max_duration"
        if progress:
            if progress.changed_files > self.config.max_changed_files:
                return "budget_exceeded:max_changed_files"
            if progress.changed_lines > self.config.max_changed_lines:
                return "budget_exceeded:max_changed_lines"
        if (
            self.config.max_usd_per_run is not None
            and self.cost_usd is not None
            and self.cost_source in ("exact", "estimated")
            and self.cost_usd >= self.config.max_usd_per_run
        ):
            return "budget_exceeded:max_usd"
        return None


def no_progress(history: list[ProgressSnapshot], streak: int = 2) -> bool:
    if len(history) < streak + 1:
        return False
    recent = history[-(streak + 1) :]
    # meaningful improvement = score increase or fewer failures
    improved = False
    for i in range(1, len(recent)):
        prev, cur = recent[i - 1], recent[i]
        if cur.score > prev.score + 0.01:
            improved = True
        if cur.acceptance_failed < prev.acceptance_failed:
            improved = True
        if cur.tests_failed < prev.tests_failed:
            improved = True
    return not improved
