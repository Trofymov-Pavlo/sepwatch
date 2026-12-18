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
    heartbeat: Annotated[Path | None, typer.Option(help="Touch after each nonempty batch")] = None,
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
                    if heartbeat is not None:
                        heartbeat.touch()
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
def sample(
    source: Path,
    out: Annotated[Path, typer.Option()] = Path("data/processed/sample/traffic.parquet"),
) -> None:
    """Extract two dense hours with pseudonymous aircraft IDs for local replay."""
    from sepwatch.storage.sample import extract_sample

    try:
        count = extract_sample(source, out)
    except FileExistsError as exc:
        raise typer.BadParameter(f"choose a new path, {out} already exists") from exc
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{count} reports written to {out}")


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


@app.command()
def bench(
    model: Annotated[Path, typer.Option(help="Model directory")] = Path("../models"),
    docs: Annotated[Path, typer.Option(help="Where loadtest.json goes")] = Path("../docs"),
    cycles: int = 12,
) -> None:
    """Load test: cycle latency for 150, 500 and 1500 aircraft (SW-082)."""
    import json

    from sepwatch.bench import report
    from sepwatch.ml.evaluate import write_reports

    setup_logging()
    logging.getLogger("sepwatch").setLevel(logging.WARNING)
    rows = report(model, cycles=cycles)
    (docs / "loadtest.json").write_text(json.dumps(rows, indent=2))
    ev = docs / "evaluation.json"
    if ev.exists():  # refresh the report with the new latencies
        write_reports(docs, json.loads(ev.read_text()), rows)
    for r in rows:
        log.warning("bench", extra=r)


ml = typer.Typer(no_args_is_help=True, help="Machine learning pipeline (SW-090..SW-097)")
app.add_typer(ml, name="ml")


@ml.command("benchmark-compact")
def benchmark_compact(
    model: Annotated[Path, typer.Option()] = Path("../models/compact"),
    out: Annotated[Path, typer.Option()] = Path("data/processed/compact-latency.json"),
) -> None:
    """Benchmark 500 aircraft with the full quantile path, excluding startup cycles."""
    import json
    from statistics import median

    from sepwatch.bench import run
    from sepwatch.ml.gbm import GBMPredictor

    predictor = GBMPredictor.load(model / "gbm")
    if predictor.quantiles is None or predictor.quantiles.vertical_scale is None:
        raise typer.BadParameter("expected a compact GBM with calibrated quantiles")
    rows = [run(500, "gbm", model, cycles=20) for _ in range(3)]
    result = {
        "cycles_per_run": 20,
        "warmup": 3,
        "median_p50_ms": median(r["predict_p50"] for r in rows),
        "median_p95_ms": median(r["predict_p95"] for r in rows),
        "runs": rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    typer.echo(json.dumps(result, indent=2))


@ml.command("inject")
def ml_inject(
    days: Annotated[list[Path], typer.Argument(help="Recorded days (test set)")],
    out: Annotated[Path, typer.Option(help="One subdirectory per day is written here")] = Path(
        "data/processed/injected"
    ),
    conflicts: Annotated[int, typer.Option(help="Conflicts to inject, all days together")] = 500,
    near: Annotated[int, typer.Option(help="Near misses (5-8 NM), all days together")] = 500,
    seed: int = 42,
) -> None:
    """Shift recorded flights in time to create conflicts with a known ground truth (SW-096)."""
    from sepwatch.ml.inject import inject_day

    setup_logging()
    if len({d.name for d in days}) != len(days):
        raise typer.BadParameter("day directories must have distinct names")
    left, left_near = conflicts, near
    for n, day in enumerate(days):
        rest = len(days) - n  # spread what is still missing over the remaining days
        done = inject_day(day, out / day.name, -(-left // rest), -(-left_near // rest), seed + n)
        found = sum(i.is_conflict for i in done)
        left, left_near = left - found, left_near - (len(done) - found)
        log.info(
            "day injected",
            extra={"day": day.name, "conflicts": found, "near_misses": len(done) - found},
        )
    if left > 0 or left_near > 0:
        log.warning(
            "not enough flights: add days",
            extra={"missing_conflicts": left, "missing_near_misses": left_near},
        )


@ml.command("build-dataset")
def ml_build_dataset(
    days: Annotated[list[Path], typer.Argument(help="Directories, one per day of recordings")],
    out: Annotated[Path, typer.Option()] = Path("data/processed/dataset.parquet"),
) -> None:
    """Build the trajectory dataset (features + residual targets)."""
    from sepwatch.ml.dataset import build

    setup_logging()
    df = build(days, out)
    log.info("dataset written", extra={"rows": df.height, "path": str(out)})


@ml.command("train")
def ml_train(
    train_days: Annotated[str, typer.Option(help="Comma separated day names")],
    val_days: Annotated[str, typer.Option(help="Comma separated day names")],
    dataset: Annotated[Path, typer.Option()] = Path("data/processed/dataset.parquet"),
    out: Annotated[Path, typer.Option()] = Path("../models/gbm"),
) -> None:
    """Train the LightGBM residual model."""
    import polars as pl

    from sepwatch.ml.gbm import train

    setup_logging()
    df = pl.read_parquet(dataset)
    tr = df.filter(pl.col("day").is_in(train_days.split(",")))
    va = df.filter(pl.col("day").is_in(val_days.split(",")))
    if set(train_days.split(",")) & set(val_days.split(",")):
        raise typer.BadParameter("train and validation days must be disjoint")
    train(tr, va, out)


@ml.command("train-compact")
def ml_train_compact(
    train_days: Annotated[str, typer.Option(help="Comma-separated training days")],
    val_days: Annotated[str, typer.Option(help="Comma-separated validation days")],
    dataset: Annotated[Path, typer.Option()] = Path("data/processed/dataset.parquet"),
    out: Annotated[Path, typer.Option()] = Path("data/processed/compact-model/gbm"),
) -> None:
    """Train the low-latency LightGBM profile and calibrate its quantiles."""
    import polars as pl

    from sepwatch.ml.gbm import train_compact

    setup_logging()
    df = pl.read_parquet(dataset)
    tr, va = ([day.strip() for day in names.split(",")] for names in (train_days, val_days))
    if missing := set(tr + va) - set(df["day"].unique()):
        raise typer.BadParameter(f"missing days: {sorted(missing)}")
    if set(tr) & set(va):
        raise typer.BadParameter("training and validation days overlap")
    train_compact(df.filter(pl.col("day").is_in(tr)), df.filter(pl.col("day").is_in(va)), out)


@ml.command("train-quantiles")
def ml_train_quantiles(
    train_days: Annotated[str, typer.Option(help="Comma separated day names")],
    val_days: Annotated[str, typer.Option(help="Comma separated day names (calibration)")],
    dataset: Annotated[Path, typer.Option()] = Path("data/processed/dataset.parquet"),
    out: Annotated[Path, typer.Option()] = Path("../models/gbm"),
) -> None:
    """Train the p10 / p90 models and their conformal calibration (SW-095)."""
    import polars as pl

    from sepwatch.ml.gbm import train_quantiles

    setup_logging()
    if set(train_days.split(",")) & set(val_days.split(",")):
        raise typer.BadParameter("train and validation days must be disjoint")
    df = pl.read_parquet(dataset)
    tr = df.filter(pl.col("day").is_in(train_days.split(",")))
    va = df.filter(pl.col("day").is_in(val_days.split(",")))
    train_quantiles(tr, va, out)


@ml.command("evaluate")
def ml_evaluate(
    test_days: Annotated[list[Path], typer.Argument(help="Test day directories")],
    dataset: Annotated[Path, typer.Option()] = Path("data/processed/dataset.parquet"),
    model: Annotated[Path, typer.Option()] = Path("../models/gbm"),
    out: Annotated[Path, typer.Option()] = Path("../docs/evaluation.json"),
    gru: Annotated[Path | None, typer.Option(help="Optional GRU replay weights (.npz)")] = None,
) -> None:
    """Trajectory and conflict-level evaluation of CV, CTRV and GBM."""
    from sepwatch.ml.evaluate import evaluate

    setup_logging()
    evaluate(test_days, dataset, model, out, gru_path=gru)
    log.info("evaluation written", extra={"path": str(out)})


if __name__ == "__main__":
    app()
