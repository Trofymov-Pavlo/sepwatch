"""Command line entry point: `sepwatch record`, `sepwatch serve`, `sepwatch simulate`..."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from sepwatch.config import get_settings
from sepwatch.logging_setup import setup_logging

app = typer.Typer(no_args_is_help=True, add_completion=False)
log = logging.getLogger("sepwatch")


@app.command()
def record(
    out: Annotated[Path | None, typer.Option(help="Output root (default: raw_data_dir)")] = None,
    flush_every: Annotated[float, typer.Option(help="Seconds between parquet flushes")] = 600.0,
) -> None:
    """Record OpenSky traffic over Switzerland to Parquet, forever (SW-003)."""
    from sepwatch.ingest.cleaning import Cleaner
    from sepwatch.ingest.opensky import OpenSkySource
    from sepwatch.storage.parquet import ParquetRecorder

    setup_logging()
    settings = get_settings()
    if not settings.has_opensky_credentials:
        log.warning("no OpenSky credentials: anonymous mode, 400 credits/day")
    recorder = ParquetRecorder(out or settings.raw_data_dir, flush_every_s=flush_every)

    async def run() -> None:
        source = OpenSkySource(settings)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        cleaner = Cleaner(keep_on_ground=True)  # keep raw data, drop only garbage
        stop_task = asyncio.ensure_future(stop.wait())
        try:
            while not stop.is_set():
                task = asyncio.ensure_future(source.next_batch())
                done, _ = await asyncio.wait({task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
                if task not in done:
                    task.cancel()
                    break
                batch = task.result()
                batch.states = cleaner.filter(batch.states, batch.t)
                if batch.states:
                    recorder.add(batch)
                log.info(
                    "recorded batch",
                    extra={
                        "aircraft": len(batch.states),
                        "credits_left": source.budget.remaining(datetime.now(UTC)),
                        "errors": source.errors,
                    },
                )
        finally:
            recorder.flush()
            await source.close()
            log.info("recorder stopped", extra={"rows": recorder.rows_written})

    asyncio.run(run())


@app.command()
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    mode: Annotated[str | None, typer.Option(help="live or replay")] = None,
    replay: Annotated[Path | None, typer.Option(help="Replay data directory")] = None,
    speed: Annotated[float | None, typer.Option(help="Replay speed")] = None,
) -> None:
    """Run the real-time pipeline and the API."""
    import uvicorn

    if mode:
        os.environ["SEPWATCH_MODE"] = mode
    if replay:
        os.environ["SEPWATCH_REPLAY_PATH"] = str(replay)
    if speed is not None:
        os.environ["SEPWATCH_REPLAY_SPEED"] = str(speed)
    get_settings.cache_clear()
    setup_logging()
    uvicorn.run("sepwatch.api.app:create_app", factory=True, host=host, port=port)


@app.command()
def simulate(
    out: Annotated[Path, typer.Option(help="Output directory")] = Path("data/sample"),
    hours: Annotated[float, typer.Option(help="Duration of the traffic")] = 2.0,
    seed: int = 42,
    conflicts: Annotated[int, typer.Option(help="Number of injected conflicts")] = 12,
) -> None:
    """Generate synthetic Swiss traffic with injected conflicts (SW-080, SW-016)."""
    from sepwatch.sim.traffic import generate

    setup_logging()
    path = generate(out, hours=hours, seed=seed, n_conflicts=conflicts)
    log.info("synthetic traffic written", extra={"path": str(path)})


if __name__ == "__main__":
    app()
