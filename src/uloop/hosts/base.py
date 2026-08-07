"""Host adapter abstract interface."""

from __future__ import annotations

from abc import ABC, abstractmethod

from uloop.models import (
    DetectionResult,
    HostCapabilities,
    HostEvidence,
    HostResult,
    HostTask,
    PreparedHostTask,
)


class HostAdapter(ABC):
    host_id: str = "base"
    display_name: str = "Base Host"

    @abstractmethod
    async def detect(self) -> DetectionResult:
        ...

    @abstractmethod
    async def capabilities(self) -> HostCapabilities:
        ...

    @abstractmethod
    async def prepare(self, task: HostTask) -> PreparedHostTask:
        ...

    @abstractmethod
    async def execute(self, task: PreparedHostTask) -> HostResult:
        ...

    @abstractmethod
    async def resume(self, session_id: str, task: HostTask) -> HostResult:
        ...

    @abstractmethod
    async def cancel(self, session_id: str) -> None:
        ...

    @abstractmethod
    async def collect_evidence(self, session_id: str) -> HostEvidence:
        ...

    def supports_headless(self, caps: HostCapabilities) -> bool:
        return caps.non_interactive or caps.headless_cli
