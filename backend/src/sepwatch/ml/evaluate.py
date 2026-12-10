"""Evaluation (SW-097): trajectory errors per horizon and phase, and conflict-level metrics
obtained by replaying test days through the real pipeline with each predictor."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
from scipy.spatial import cKDTree

from sepwatch.config import Settings
from sepwatch.geo.units import M_PER_NM, ft_to_m
from sepwatch.ingest.replay import ReplaySource
from sepwatch.ml.gbm import GBMPredictor, predict_residuals
from sepwatch.models import AlertStatus
from sepwatch.pipeline import Pipeline

log = logging.getLogger(__name__)


def trajectory_errors(test: pl.DataFrame, model_dir: Path) -> pl.DataFrame:
    """Horizontal error (m) per horizon for CV, CTRV and GBM on the same samples."""
    m = GBMPredictor.load(model_dir)
    r = predict_residuals(m.boosters, test)
    df = test.with_columns(
        cv=(pl.col("ra") ** 2 + pl.col("rc") ** 2).sqrt(),
        ctrv=(pl.col("ctrv_a") ** 2 + pl.col("ctrv_c") ** 2).sqrt(),
        gbm=pl.Series(np.hypot(test["ra"].to_numpy() - r["ra"], test["rc"].to_numpy() - r["rc"])),
        cv_z=pl.col("rz").abs(),
        gbm_z=pl.Series(np.abs(test["rz"].to_numpy() - r["rz"])),
        manoeuvre=(pl.col("vz").abs() > 2.5) | (pl.col("turn_rate").abs() > 0.5),
    )
    return df


def summarize_errors(df: pl.DataFrame) -> pl.DataFrame:
    return (
        df.group_by("h")
        .agg(
            pl.len().alias("n"),
            *[pl.col(c).mean().alias(f"{c}_mean") for c in ("cv", "ctrv", "gbm")],
            *[pl.col(c).quantile(0.95).alias(f"{c}_p95") for c in ("cv", "ctrv", "gbm")],
            pl.col("cv_z").mean().alias("cv_z_mean"),
            pl.col("gbm_z").mean().alias("gbm_z_mean"),
        )
        .sort("h")
    )


@dataclass
class ConflictMetrics:
    predictor: str
    hours: float
    alerts: int
    true_alerts: int
    false_alerts: int
    gt_conflicts: int
    detected: int
    median_lead_s: float | None

    @property
    def recall(self) -> float:
        return self.detected / self.gt_conflicts if self.gt_conflicts else float("nan")

    @property
    def precision(self) -> float:
        return self.true_alerts / self.alerts if self.alerts else float("nan")

    @property
    def false_per_hour(self) -> float:
        return self.false_alerts / self.hours

    def row(self) -> dict[str, Any]:
        return {
            "predictor": self.predictor,
            "alerts": self.alerts,
            "precision": round(self.precision, 3),
            "recall": round(self.recall, 3),
            "false_alerts_per_h": round(self.false_per_hour, 1),
            "median_lead_s": self.median_lead_s,
            "gt_conflicts": self.gt_conflicts,
        }


def replay_conflicts(path: Path, predictor: str, model_dir: Path) -> ConflictMetrics:
    """Replay a day; ground truth = losses of separation between tracked positions."""
    settings = Settings(predictor=predictor, model_dir=model_dir)
    src = ReplaySource.from_path(path, speed=0)
    p = Pipeline(settings, src)
    s_h = settings.sep_horizontal_nm * M_PER_NM
    s_v = float(ft_to_m(settings.sep_vertical_ft - p.detector.params.vertical_tolerance_ft))
    los_t: dict[tuple[str, str], float] = {}  # first time of actual loss of separation
    first_alert: dict[tuple[str, str], float] = {}
    alerts: dict[int, tuple[tuple[str, str], str | None]] = {}
    for b in src.batches:
        p.step(b)
        tracks = list(p.tracker.active())
        if len(tracks) > 1:
            pos = np.stack([t.state_at(b.t)[:3] for t in tracks])
            for i, j in cKDTree(pos[:, :2]).query_pairs(s_h):
                if abs(pos[i, 2] - pos[j, 2]) < s_v:
                    a, c = sorted((tracks[i].icao24, tracks[j].icao24))
                    los_t.setdefault((a, c), b.t)
        for al in p.alerts.alerts.values():
            if al.status != AlertStatus.PENDING:
                first_alert.setdefault(al.key, al.first_seen)
                alerts[al.id] = (al.key, al.outcome)
    for al in p.alerts.alerts.values():
        if al.status != AlertStatus.PENDING:
            alerts[al.id] = (al.key, al.outcome)
    hours = (src.end_t - src.start_t) / 3600
    true_alerts = sum(1 for k, _ in alerts.values() if k in los_t)
    detected, leads = 0, []
    for k, t in los_t.items():
        fa = first_alert.get(k)
        if fa is not None and fa <= t:
            detected += 1
            leads.append(t - fa)
    return ConflictMetrics(
        predictor=predictor,
        hours=hours,
        alerts=len(alerts),
        true_alerts=true_alerts,
        false_alerts=len(alerts) - true_alerts,
        gt_conflicts=len(los_t),
        detected=detected,
        median_lead_s=float(np.median(leads)) if leads else None,
    )


def evaluate(test_days: list[Path], dataset: Path, model_dir: Path, out: Path) -> dict[str, Any]:
    df = pl.read_parquet(dataset).filter(pl.col("day").is_in([d.name for d in test_days]))
    errors = trajectory_errors(df, model_dir)
    summary = summarize_errors(errors)
    manoeuvre = summarize_errors(errors.filter(pl.col("manoeuvre")))
    conflicts: dict[str, list[ConflictMetrics]] = {}
    for name in ("cv", "ctrv", "gbm"):
        conflicts[name] = [replay_conflicts(d, name, model_dir.parent) for d in test_days]
    agg = []
    for name, ms in conflicts.items():
        tot = ConflictMetrics(
            name,
            sum(m.hours for m in ms),
            sum(m.alerts for m in ms),
            sum(m.true_alerts for m in ms),
            sum(m.false_alerts for m in ms),
            sum(m.gt_conflicts for m in ms),
            sum(m.detected for m in ms),
            float(np.median([m.median_lead_s for m in ms if m.median_lead_s is not None]))
            if any(m.median_lead_s is not None for m in ms)
            else None,
        )
        agg.append(tot.row())
    result = {
        "test_days": [d.name for d in test_days],
        "trajectory": summary.to_dicts(),
        "trajectory_manoeuvring": manoeuvre.to_dicts(),
        "conflicts": agg,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    (out.parent / "EVALUATION.md").write_text(render_markdown(result))
    return result


def _pct(new: float, old: float) -> str:
    return f"{(new - old) / old * 100:+.0f} %"


def render_markdown(result: dict[str, Any]) -> str:
    """docs/EVALUATION.md, generated from evaluation.json (SW-097)."""
    c = {r["predictor"]: r for r in result["conflicts"]}
    lines = [
        "# Évaluation",
        "",
        "> Fichier généré par `sepwatch ml evaluate` : ne pas modifier à la main.",
        "",
        f"Jours de test : {', '.join(result['test_days'])}.",
        "",
        "## Niveau conflits (rejeu complet du pipeline)",
        "",
        "Vérité terrain : pertes de séparation réellement observées entre les pistes "
        "(< 5 NM et < 800 ft, soit 1000 ft moins la tolérance).",
        "",
        "| Prédicteur | Alertes | Précision | Rappel | Fausses alertes / h "
        "| Anticipation médiane |",
        "|---|---|---|---|---|---|",
    ]
    for r in result["conflicts"]:
        lead = "n/a" if r["median_lead_s"] is None else f"{r['median_lead_s']:.0f} s"
        lines.append(
            f"| {r['predictor'].upper()} | {r['alerts']} | {r['precision']:.2f} | "
            f"{r['recall']:.2f} | {r['false_alerts_per_h']} | {lead} |"
        )
    if "cv" in c and "gbm" in c:
        lines += [
            "",
            "**GBM vs CV : fausses alertes "
            f"{_pct(c['gbm']['false_alerts_per_h'], c['cv']['false_alerts_per_h'])}"
            f", rappel {c['gbm']['recall']:.2f} contre {c['cv']['recall']:.2f}.**",
        ]
    lines += [
        "",
        "## Erreur de trajectoire horizontale (m)",
        "",
        "| Horizon | CV moy. | CTRV moy. | GBM moy. | GBM vs CV | CV p95 | GBM p95 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in result["trajectory"]:
        lines.append(
            f"| {r['h']:.0f} s | {r['cv_mean']:.0f} | {r['ctrv_mean']:.0f} | {r['gbm_mean']:.0f} | "
            f"{_pct(r['gbm_mean'], r['cv_mean'])} | {r['cv_p95']:.0f} | {r['gbm_p95']:.0f} |"
        )
    lines += [
        "",
        "## Pendant les manœuvres (virage > 0,5 °/s ou |vz| > 2,5 m/s)",
        "",
        "| Horizon | Échantillons | CV moy. | CTRV moy. | GBM moy. | GBM vs CV |",
        "|---|---|---|---|---|---|",
    ]
    for r in result["trajectory_manoeuvring"]:
        lines.append(
            f"| {r['h']:.0f} s | {r['n']} | {r['cv_mean']:.0f} | {r['ctrv_mean']:.0f} | "
            f"{r['gbm_mean']:.0f} | {_pct(r['gbm_mean'], r['cv_mean'])} |"
        )
    lines += [
        "",
        "## Erreur verticale moyenne (m)",
        "",
        "| Horizon | CV | GBM |",
        "|---|---|---|",
    ]
    for r in result["trajectory"]:
        lines.append(f"| {r['h']:.0f} s | {r['cv_z_mean']:.0f} | {r['gbm_z_mean']:.0f} |")
    lines += [
        "",
        "## Limites",
        "",
        "- Ces chiffres viennent du **trafic synthétique** (`sepwatch simulate`) : ils valident "
        "la méthode et le code, pas la performance sur du trafic réel. Le modèle apprend en partie "
        "la dynamique du simulateur (montées, mises en palier, virages aux points de route).",
        "- Les vrais résultats viendront des données OpenSky enregistrées (`sepwatch record`), "
        "avec exactement les mêmes commandes.",
        "- CTRV fait plus de fausses alertes que CV : prolonger un virage en cours se trompe "
        "souvent, car les virages du simulateur (et du réel) s'arrêtent à un cap précis.",
        "",
    ]
    return "\n".join(lines)
