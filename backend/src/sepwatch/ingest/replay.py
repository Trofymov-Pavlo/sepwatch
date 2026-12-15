"""Replay source: plays recorded batches back at a chosen speed (SW-015)."""

from __future__ import annotations

import asyncio
from bisect import bisect_left
from pathlib import Path

from sepwatch.models import Batch
from sepwatch.storage.parquet import frame_to_batches, read_dir

ALLOWED_SPEEDS = (0.0, 1.0, 5.0, 10.0, 30.0, 60.0)


class ReplaySource:
    """Same interface as the live source. Time is simulated: `speed` x real time.

    speed == 0 means "as fast as possible" (used by tests and offline evaluation).
    """

    mode = "replay"

    def __init__(
        self,
        batches: list[Batch],
        speed: float = 10.0,
        loop: bool = False,
        name: str = "replay",
    ) -> None:
        if not batches:
            raise ValueError("replay needs at least one batch")
        self.batches = sorted(batches, key=lambda b: b.t)
        self._times = [b.t for b in self.batches]
        self.speed = speed
        self.loop = loop
        self.name = name
        self._idx = 0
        self._running = asyncio.Event()
        self._running.set()
        self._cursor_changed = False

    @classmethod
    def from_path(cls, path: Path, speed: float = 10.0, loop: bool = False) -> ReplaySource:
        return cls(frame_to_batches(read_dir(path)), speed=speed, loop=loop, name=path.name)

    # ---- controls -------------------------------------------------------
    @property
    def start_t(self) -> float:
        return self._times[0]

    @property
    def end_t(self) -> float:
        return self._times[-1]

    @property
    def current_t(self) -> float:
        return self._times[min(self._idx, len(self._times) - 1)]

    @property
    def paused(self) -> bool:
        return not self._running.is_set()

    @property
    def finished(self) -> bool:
        return self._idx >= len(self.batches) and not self.loop

    def pause(self) -> None:
        self._running.clear()

    def play(self) -> None:
        self._running.set()

    def set_speed(self, speed: float) -> None:
        if speed < 0:
            raise ValueError("speed must be >= 0")
        self.speed = speed

    def seek(self, t: float) -> None:
        self._idx = min(bisect_left(self._times, t), len(self._times) - 1)
        self._cursor_changed = True

    # ---- TrafficSource --------------------------------------------------
    async def next_batch(self) -> Batch:
        await self._running.wait()
        if self._idx >= len(self.batches):
            if not self.loop:
                raise StopAsyncIteration
            self._idx = 0
            self._cursor_changed = True
        batch = self.batches[self._idx]
        if self._idx > 0 and self.speed > 0 and not self._cursor_changed:
            gap = batch.t - self.batches[self._idx - 1].t
            await asyncio.sleep(max(gap, 0.0) / self.speed)
        self._cursor_changed = False
        self._idx += 1
        return batch

    async def close(self) -> None:
        return None
