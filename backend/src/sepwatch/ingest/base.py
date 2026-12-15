"""The TrafficSource interface shared by live and replay sources (ADR-002)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from sepwatch.models import Batch


@runtime_checkable
class TrafficSource(Protocol):
    mode: str

    async def next_batch(self) -> Batch:
        """Wait until the next cycle is due and return its reports (possibly empty)."""
        ...

    async def close(self) -> None: ...
