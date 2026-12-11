"""Prometheus metrics (SW-066), read from the pipeline state at scrape time."""

from __future__ import annotations

from collections.abc import Iterator

from prometheus_client import CollectorRegistry, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from sepwatch.pipeline import Pipeline

CYCLE_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class PipelineCollector(Collector):
    def __init__(self, pipeline: Pipeline) -> None:
        self.p = pipeline

    def collect(self) -> Iterator[Metric]:
        p, st = self.p, self.p.stats
        yield CounterMetricFamily("sepwatch_cycles", "Pipeline cycles run", value=st.cycle)
        yield GaugeMetricFamily("sepwatch_tracks", "Tracks sent to the detector", value=st.tracks)
        yield GaugeMetricFamily("sepwatch_reports", "Reports in the last batch", value=st.reports)
        stage = GaugeMetricFamily(
            "sepwatch_stage_duration_seconds",
            "Duration of each stage, last cycle",
            labels=["stage"],
        )
        for name, ms in st.timings_ms.items():
            stage.add_metric([name], ms / 1000.0)
        yield stage
        active = GaugeMetricFamily("sepwatch_alerts_active", "Visible alerts", labels=["level"])
        counts = {"stca": 0, "mtcd": 0}
        for a in (p.last_snapshot or {}).get("alerts", []):
            counts[a["level"]] = counts.get(a["level"], 0) + 1
        for level, n in counts.items():
            active.add_metric([level], n)
        yield active
        outcomes = CounterMetricFamily(
            "sepwatch_alerts_closed", "Closed alerts by ground-truth outcome", labels=["outcome"]
        )
        for k, n in st.outcomes.items():
            outcomes.add_metric([k], n)
        yield outcomes
        rejected = CounterMetricFamily(
            "sepwatch_reports_rejected", "Reports dropped by the cleaner", labels=["reason"]
        )
        for k, n in p.cleaner.rejections.items():
            rejected.add_metric([k], n)
        yield rejected
        errors = getattr(p.source, "errors", None)
        if errors is not None:
            yield CounterMetricFamily(
                "sepwatch_ingest_errors", "OpenSky request errors", value=errors
            )
        credits = st_credits(p)
        if credits is not None:
            yield GaugeMetricFamily(
                "sepwatch_opensky_credits_left", "OpenSky credits left today", value=credits
            )


def st_credits(p: Pipeline) -> float | None:
    v = p.stats_payload().get("credits_left")
    return None if v is None else float(v)


def make_registry(pipeline: Pipeline) -> tuple[CollectorRegistry, Histogram]:
    """A registry per app (tests build several apps in one process)."""
    reg = CollectorRegistry()
    reg.register(PipelineCollector(pipeline))
    hist = Histogram(
        "sepwatch_cycle_seconds", "Total cycle duration", buckets=CYCLE_BUCKETS, registry=reg
    )
    return reg, hist
