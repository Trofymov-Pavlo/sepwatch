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
        self._changed = asyncio.Event()
        self._paused = False
        self._current = self._times[0]
        self.seek_history: list[Batch] | None = None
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
        return self._current

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def finished(self) -> bool:
        return self._idx >= len(self.batches) and not self.loop

    def pause(self) -> None:
        self._paused = True
        self._changed.set()

    def play(self) -> None:
        self._paused = False
        self._changed.set()

    def set_speed(self, speed: float) -> None:
        if speed < 0:
            raise ValueError("speed must be >= 0")
        self.speed = speed
        self._changed.set()

    def seek(self, t: float) -> None:
        self._idx = min(bisect_left(self._times, t), len(self._times) - 1)
        self._cursor_changed = True
        self._current = self._times[self._idx]
        self._changed.set()

    # ---- TrafficSource --------------------------------------------------
    async def next_batch(self) -> Batch:
        # Controls can arrive during a long gap. Always re-read the cursor after waking.
        while True:
            self._changed.clear()
            if self._paused and not self._cursor_changed:
                await self._changed.wait()
                continue
            if self._idx >= len(self.batches):
                if not self.loop:
                    raise StopAsyncIteration
                self._idx = 0
            batch = self.batches[self._idx]
            if self._idx and self.speed > 0 and not self._cursor_changed:
                delay = (batch.t - self._times[self._idx - 1]) / self.speed
                try:
                    async with asyncio.timeout(delay):
                        await self._changed.wait()
                    continue
                except TimeoutError:
                    if self._changed.is_set():
                        continue
            # A paused seek emits exactly one frame. Warm up tracks from prior reports.
            self.seek_history = (
                self.batches[max(0, self._idx - 6) : self._idx] if self._cursor_changed else None
            )
            self._cursor_changed = False
            self._current = batch.t
            self._idx += 1
            return batch

    async def close(self) -> None:
        return None
