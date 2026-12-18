"""Evaluation (SW-097): trajectory errors per horizon and phase, and conflict-level metrics
obtained by replaying test days through the real pipeline with each predictor."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
from scipy.spatial import cKDTree

from sepwatch.config import Settings
from sepwatch.geo.units import M_PER_NM, ft_to_m
from sepwatch.ingest.replay import ReplaySource
from sepwatch.ml.gbm import GBMPredictor, coverage, predict_residuals
from sepwatch.ml.gru import GRUReplay
from sepwatch.models import AlertStatus
from sepwatch.pipeline import Pipeline
from sepwatch.prediction.base import Predictor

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
class AlertRecord:
    """What happened to one alert, for the error analysis (SW-099)."""

    key: tuple[str, str]
    callsigns: tuple[str | None, str | None]
    t_first: float
    level: str  # highest level reached
    pred_d_min_nm: float  # predicted minimum distance when the alert first showed
    pred_t_cpa_s: float
    probability: float | None
    state0: tuple[np.ndarray, np.ndarray]  # Kalman states of a and b at the first alert
    state1: tuple[np.ndarray, np.ndarray] | None = None  # at the predicted CPA time
    last: tuple[np.ndarray, np.ndarray] | None = None  # last seen, if a track ended before
    observed_min_h_nm: float | None = None
    observed_v_ft: float | None = None
    true_conflict: bool = False

    def cause(self) -> str:
        """Why the prediction was wrong, from what the aircraft did until the predicted CPA."""
        end = self.state1 or self.last
        if end is None:
            return "piste perdue"
        turn, dvz, dgs = 0.0, 0.0, 0.0
        for s0, s1 in zip(self.state0, end, strict=True):
            h0, h1 = np.degrees(np.arctan2(s0[3], s0[4])), np.degrees(np.arctan2(s1[3], s1[4]))
            turn = max(turn, abs((h1 - h0 + 180) % 360 - 180))
            dvz = max(dvz, abs(s1[5] - s0[5]))
            dgs = max(dgs, abs(np.hypot(s1[3], s1[4]) - np.hypot(s0[3], s0[4])))
        if turn > 15:
            return "virage"
        if dvz > 2.5:
            return "changement vertical"
        if dgs > 10:
            return "changement de vitesse"
        if self.state1 is None:
            low = min(float(end[0][2]), float(end[1][2])) < 1500.0
            return "atterrissage" if low else "sortie de zone"
        if self.observed_min_h_nm is not None and self.observed_min_h_nm < 5.0:
            return "séparation verticale suffisante"
        return "géométrie limite"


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
    records: list[AlertRecord] = field(default_factory=list)
    missed: list[tuple[str, str]] = field(default_factory=list)
    leads: list[float] = field(default_factory=list)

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


def replay_conflicts(
    path: Path,
    predictor: str,
    model_dir: Path,
    threshold: float | None = None,
    *,
    model: Predictor | None = None,
) -> ConflictMetrics:
    """Replay a day; ground truth = losses of separation between tracked positions."""
    settings = Settings(
        predictor="cv" if model is not None else predictor,
        model_dir=model_dir,
        conflict_probability_threshold=threshold,
    )
    src = ReplaySource.from_path(path, speed=0)
    p = Pipeline(settings, src)
    if model is not None:
        p.predictor = model
    s_h = settings.sep_horizontal_nm * M_PER_NM
    s_v = float(ft_to_m(settings.sep_vertical_ft - p.detector.params.vertical_tolerance_ft))
    los_t: dict[tuple[str, str], float] = {}  # first time of actual loss of separation
    first_alert: dict[tuple[str, str], float] = {}
    alerts: dict[int, tuple[tuple[str, str], str | None]] = {}
    records: dict[int, AlertRecord] = {}
    for b in src.batches:
        p.step(b)
        _follow_alerts(p, b.t, records)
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
    detected, leads, missed = 0, [], []
    for k, t in los_t.items():
        fa = first_alert.get(k)
        if fa is not None and fa <= t:
            detected += 1
            leads.append(t - fa)
        else:
            missed.append(k)
    for r in records.values():
        r.true_conflict = r.key in los_t
    return ConflictMetrics(
        predictor=predictor,
        hours=hours,
        alerts=len(alerts),
        true_alerts=true_alerts,
        false_alerts=len(alerts) - true_alerts,
        gt_conflicts=len(los_t),
        detected=detected,
        median_lead_s=float(np.median(leads)) if leads else None,
        records=list(records.values()),
        missed=missed,
        leads=leads,
    )


def _follow_alerts(p: Pipeline, t: float, records: dict[int, AlertRecord]) -> None:
    """Record the aircraft states at the first alert and at the predicted CPA time."""
    for al in p.alerts.alerts.values():
        if al.status == AlertStatus.PENDING:
            continue
        r = records.get(al.id)
        ta, tb = p.tracker.tracks.get(al.a), p.tracker.tracks.get(al.b)
        if r is None:
            if ta is None or tb is None:
                continue
            c = al.candidate
            r = records[al.id] = AlertRecord(
                key=al.key,
                callsigns=(ta.callsign, tb.callsign),
                t_first=t,
                level=al.max_level.value,
                pred_d_min_nm=c.d_h_min_nm,
                pred_t_cpa_s=c.t_cpa,
                probability=c.probability,
                state0=(ta.state_at(t), tb.state_at(t)),
            )
        r.level = al.max_level.value
        r.observed_min_h_nm = al.observed_min_h_nm
        r.observed_v_ft = al.observed_v_at_min_ft
    for r in records.values():
        if r.state1 is not None:
            continue
        ta, tb = p.tracker.tracks.get(r.key[0]), p.tracker.tracks.get(r.key[1])
        if ta is None or tb is None:
            continue
        # state at the last update of each track, not extrapolated while coasting
        states = (ta.state_at(ta.t), tb.state_at(tb.t))
        if t >= r.t_first + r.pred_t_cpa_s:
            r.state1 = states
        else:
            r.last = states


def _aggregate(name: str, ms: list[ConflictMetrics]) -> ConflictMetrics:
    leads = [x for m in ms for x in m.leads]
    return ConflictMetrics(
        name,
        sum(m.hours for m in ms),
        sum(m.alerts for m in ms),
        sum(m.true_alerts for m in ms),
        sum(m.false_alerts for m in ms),
        sum(m.gt_conflicts for m in ms),
        sum(m.detected for m in ms),
        float(np.median(leads)) if leads else None,
        records=[r for m in ms for r in m.records],
        missed=[k for m in ms for k in m.missed],
        leads=leads,
    )


def error_analysis(m: ConflictMetrics, worst: int = 20) -> dict[str, Any]:
    """Causes of the false alerts, the worst ones, and the missed conflicts (SW-099)."""
    false = [r for r in m.records if not r.true_conflict]
    causes: dict[str, int] = {}
    for r in false:
        causes[r.cause()] = causes.get(r.cause(), 0) + 1
    # worst = STCA first, then the most confident prediction (smallest predicted distance)
    false.sort(key=lambda r: (r.level != "stca", r.pred_d_min_nm))
    return {
        "predictor": m.predictor,
        "false_alerts": len(false),
        "causes": dict(sorted(causes.items(), key=lambda kv: -kv[1])),
        "worst": [
            {
                "callsigns": " / ".join(c or "?" for c in r.callsigns),
                "level": r.level,
                "pred_d_min_nm": round(r.pred_d_min_nm, 2),
                "pred_t_cpa_s": round(r.pred_t_cpa_s),
                "observed_min_h_nm": r.observed_min_h_nm,
                "observed_v_ft": r.observed_v_ft,
                "cause": r.cause(),
            }
            for r in false[:worst]
        ],
        "missed": [" / ".join(k) for k in m.missed],
    }


def evaluate(
    test_days: list[Path],
    dataset: Path,
    model_dir: Path,
    out: Path,
    thresholds: tuple[float, ...] = (0.3, 0.5, 0.7, 0.9),
    gru_path: Path | None = None,
) -> dict[str, Any]:
    df = pl.read_parquet(dataset).filter(pl.col("day").is_in([d.name for d in test_days]))
    errors = trajectory_errors(df, model_dir)
    summary = summarize_errors(errors)
    manoeuvre = summarize_errors(errors.filter(pl.col("manoeuvre")))
    model = GBMPredictor.load(model_dir)
    q = model.quantiles
    runs: list[tuple[str, str, float | None]] = [
        ("cv", "cv", None),
        ("ctrv", "ctrv", None),
        ("gbm", "gbm", None),
    ]
    if gru_path is not None:
        runs.append(("gru", "gru", None))
    if q is not None:
        runs += [(f"gbm p>={th:g}", "gbm", th) for th in thresholds]
    agg: dict[str, ConflictMetrics] = {}
    for label, predictor, th in runs:
        # Reuse the exact --model directory. The live registry otherwise resolves
        # parent/gbm and may silently fall back to CTRV for a custom directory.
        ms = []
        for d in test_days:
            chosen: Predictor | None = model if predictor == "gbm" else None
            if predictor == "gru" and gru_path is not None:
                chosen = GRUReplay(gru_path)
            ms.append(replay_conflicts(d, predictor, model_dir.parent, th, model=chosen))
        agg[label] = _aggregate(label, ms)
        log.info("replayed", extra={"run": label, **agg[label].row()})
    result: dict[str, Any] = {
        "test_days": [d.name for d in test_days],
        "trajectory": summary.to_dicts(),
        "trajectory_manoeuvring": manoeuvre.to_dicts(),
        "conflicts": [m.row() for m in agg.values()],
        "errors": [error_analysis(agg[k]) for k in ("cv", "gbm")],
    }
    if q is not None:
        result["coverage"] = coverage(q, df).to_dicts()
        if q.vertical_scale is not None:
            result["vertical_calibration"] = "relative"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    load_file = out.parent / "loadtest.json"
    load = json.loads(load_file.read_text()) if load_file.exists() else None
    write_reports(out.parent, result, load)
    return result


CAUSES_EN = {
    "piste perdue": "track lost",
    "virage": "turn",
    "changement vertical": "vertical rate change",
    "changement de vitesse": "speed change",
    "atterrissage": "landing",
    "sortie de zone": "left the area",
    "séparation verticale suffisante": "vertical separation sufficient",
    "géométrie limite": "borderline geometry",
}


def _pct(new: float, old: float, lang: str = "fr") -> str:
    if old == 0:
        return "n/a"
    v = (new - old) / old * 100
    return f"{v:+.0f}%" if lang == "en" else f"{v:+.0f} %"


def write_reports(docs: Path, result: dict[str, Any], load: list[dict[str, Any]] | None) -> None:
    """EVALUATION.md (French) and EVALUATION.en.md, from the same numbers."""
    # The notebook illustrates a fixed simulation, independent of custom replay runs.
    show_cv = result["test_days"] == ["day8", "day9"] and all(
        (docs / "cv" / name).is_file() for name in ("phases.png", "errors.png", "examples.png")
    )
    gru_file = docs / "gru.json"
    gru = json.loads(gru_file.read_text()) if gru_file.is_file() else None
    if gru and (
        gru["test"] != result["test_days"]
        or [(r["h"], r["n"], r["gbm_m"]) for r in gru["metrics"]]
        != [(r["h"], r["n"], r["gbm_mean"]) for r in result["trajectory"]]
    ):
        gru = None
    for lang, name in (("fr", "EVALUATION.md"), ("en", "EVALUATION.en.md")):
        report = render_markdown(result, load, lang=lang, show_cv=show_cv and lang == "fr", gru=gru)
        (docs / name).write_text(report)


def render_markdown(
    result: dict[str, Any],
    load: list[dict[str, Any]] | None = None,
    lang: str = "fr",
    *,
    show_cv: bool = False,
    gru: dict[str, Any] | None = None,
) -> str:
    """docs/EVALUATION.md (lang="fr") and docs/EVALUATION.en.md, from evaluation.json (SW-097)."""

    def L(fr: str, en: str) -> str:
        return en if lang == "en" else fr

    def pct(new: float, old: float) -> str:
        return _pct(new, old, lang)

    c = {r["predictor"]: r for r in result["conflicts"]}
    lines = [
        L("# Évaluation", "# Evaluation"),
        "",
        L(
            "> Fichier généré par `sepwatch ml evaluate` : ne pas modifier à la main.",
            "> Generated by `sepwatch ml evaluate`: do not edit by hand.",
        ),
        "",
        L("Jours de test : ", "Test days: ") + f"{', '.join(result['test_days'])}.",
        "",
        L(
            "## Niveau conflits (rejeu complet du pipeline)",
            "## Conflict level (full replay of the pipeline)",
        ),
        "",
        L(
            "Vérité terrain : pertes de séparation réellement observées entre les pistes "
            "(< 5 NM et < 800 ft, soit 1000 ft moins la tolérance).",
            "Ground truth: separation losses actually observed between tracks "
            "(< 5 NM and < 800 ft, i.e. 1000 ft minus the tolerance).",
        ),
        "",
        L(
            "| Prédicteur | Alertes | Précision | Rappel | Fausses alertes / h "
            "| Anticipation médiane |",
            "| Predictor | Alerts | Precision | Recall | False alerts / h | Median lead time |",
        ),
        "|---|---|---|---|---|---|",
    ]
    for r in result["conflicts"]:
        lead = "n/a" if r["median_lead_s"] is None else f"{r['median_lead_s']:.0f} s"
        name = r["predictor"].upper().replace(">=", " ≥ ")
        lines.append(
            f"| {name} | {r['alerts']} | {r['precision']:.2f} | "
            f"{r['recall']:.2f} | {r['false_alerts_per_h']} | {lead} |"
        )
    if "cv" in c and "gbm" in c:
        gain = pct(c["gbm"]["false_alerts_per_h"], c["cv"]["false_alerts_per_h"])
        lines += [
            "",
            L(
                f"**GBM vs CV : fausses alertes {gain}, rappel {c['gbm']['recall']:.2f} "
                f"contre {c['cv']['recall']:.2f}.**",
                f"**GBM vs CV: false alerts {gain}, recall {c['gbm']['recall']:.2f} "
                f"against {c['cv']['recall']:.2f}.**",
            ),
        ]
    prob = [r for r in result["conflicts"] if r["predictor"].startswith("gbm p")]
    if prob:
        lines += [
            "",
            L(
                "### Alerte sur la probabilité de conflit (SW-055)",
                "### Alerting on the conflict probability (SW-055)",
            ),
            "",
            L(
                "Les lignes `GBM P>=x` alertent quand la probabilité de perte de séparation, "
                "estimée par Monte-Carlo (200 tirages par paire) à partir du couloir p10-p90 du "
                "modèle, dépasse le seuil x. Un seuil bas alerte plus tôt et plus souvent ; un "
                "seuil haut réduit les fausses alertes au risque d'en manquer.",
                "The `GBM P>=x` rows alert when the probability of losing separation, estimated "
                "by Monte Carlo (200 draws per pair) from the model's p10-p90 corridor, exceeds "
                "the threshold x. A low threshold alerts earlier and more often; a high one "
                "removes false alerts at the risk of missing some.",
            ),
            "",
            L(
                "| Seuil | Alertes | Précision | Rappel | Fausses alertes / h | vs CV "
                "| Anticipation médiane |",
                "| Threshold | Alerts | Precision | Recall | False alerts / h | vs CV "
                "| Median lead time |",
            ),
            "|---|---|---|---|---|---|---|",
        ]
        for r in prob:
            lead = "n/a" if r["median_lead_s"] is None else f"{r['median_lead_s']:.0f} s"
            lines.append(
                f"| {r['predictor'].split('>=')[1]} | {r['alerts']} | {r['precision']:.2f} | "
                f"{r['recall']:.2f} | {r['false_alerts_per_h']} | "
                f"{pct(r['false_alerts_per_h'], c['cv']['false_alerts_per_h'])} | {lead} |"
            )
        # only true when nothing was missed: injected recorded flights are not straight lines
        if all(r["recall"] == 1.0 for r in prob):
            lines += [
                "",
                L(
                    "Le rappel reste à 100 % parce que les conflits injectés par le simulateur "
                    "sont "
                    "des trajectoires droites, donc certaines. Le vrai prix d'un seuil élevé est "
                    "l'**anticipation** : l'alerte arrive quand l'incertitude s'est assez réduite, "
                    "donc plus tard. Le choix du seuil est un compromis opérationnel entre fausses "
                    "alertes et préavis, à faire avec des contrôleurs.",
                    "Recall stays at 100% because the conflicts injected by the simulator are "
                    "straight trajectories, so they are certain. The real cost of a high threshold "
                    "is the **lead time**: the alert only comes once the uncertainty has shrunk "
                    "enough, so later. Choosing the threshold is an operational trade-off between "
                    "false alerts and warning time, to be made with controllers.",
                ),
            ]
    lines += [
        "",
        L("## Erreur de trajectoire horizontale (m)", "## Horizontal trajectory error (m)"),
        "",
        L(
            "| Horizon | CV moy. | CTRV moy. | GBM moy. | GBM vs CV | CV p95 | GBM p95 |",
            "| Horizon | CV mean | CTRV mean | GBM mean | GBM vs CV | CV p95 | GBM p95 |",
        ),
        "|---|---|---|---|---|---|---|",
    ]
    for r in result["trajectory"]:
        lines.append(
            f"| {r['h']:.0f} s | {r['cv_mean']:.0f} | {r['ctrv_mean']:.0f} | {r['gbm_mean']:.0f} | "
            f"{pct(r['gbm_mean'], r['cv_mean'])} | {r['cv_p95']:.0f} | {r['gbm_p95']:.0f} |"
        )
    if gru:
        lines += [
            "",
            L(
                "### GRU et LightGBM sur les mêmes pistes",
                "### GRU and LightGBM on the same tracks",
            ),
            "",
            L(
                "Le GRU utilise cinq observations espacées de 30 s. Pour les pistes récentes, "
                "la première observation est répétée à gauche. Le modèle apprend sur les jours "
                "1 à 6 et la validation du jour 7 sélectionne les poids. Le tableau compare "
                "les erreurs horizontales moyennes sur les jours synthétiques 8 et 9.",
                "The GRU uses five observations 30 s apart. Short tracks are left-padded with "
                "their first observation. Training uses days 1 to 6 and day 7 selects the "
                "checkpoint. The table compares mean horizontal errors on synthetic days 8 and 9.",
            ),
            "",
            "| Horizon | N | LightGBM (m) | GRU (m) | GRU vs GBM |",
            "|---|---:|---:|---:|---:|",
        ]
        for row in gru["metrics"]:
            delta = (row["gru_m"] / row["gbm_m"] - 1) * 100
            lines.append(
                f"| {row['h']} s | {row['n']} | {row['gbm_m']:.0f} | {row['gru_m']:.0f} | "
                f"{delta:+.2f}% |"
            )
        lines += [
            "",
            L(
                "Le tableau des conflits donne aussi le rappel et le préavis du GRU en replay.",
                "The conflict table also reports GRU recall and lead time in replay.",
            )
            if "gru" in c
            else L(
                "Cette exécution compare le GRU sur les positions prévues uniquement.",
                "This run compares the GRU on predicted positions only.",
            ),
            "",
            f"[TorchScript · {gru['parameters']} "
            + L("paramètres", "parameters")
            + "](../backend/train_gru.py) · "
            "[JSON](gru.json)",
        ]
    if show_cv:
        lines += [
            "",
            "### Où la vitesse constante échoue-t-elle ?",
            "",
            "Le [notebook](../backend/exploration.ipynb) reproduit les journées synthétiques "
            "day8 et day9. Chaque piste confirmée est échantillonnée toutes les 30 s. "
            "La phase est déterminée au départ de la prédiction, sans lissage.",
            "",
            "![Répartition des prédictions par phase de vol](cv/phases.png)",
            "",
            "À deux minutes, l'erreur horizontale moyenne atteint 2 032 m en montée "
            "contre 770 m en croisière. Seules les prédictions dont la cible est encore "
            "observable sont retenues. À cet horizon, le palier bas ne compte que 79 "
            "échantillons sur 39 646.",
            "",
            "![Erreurs horizontale et verticale par phase et par horizon](cv/errors.png)",
            "",
            "Deux cas extrêmes illustrent l'effet d'un changement de vitesse. "
            "Après le virage, l'avion se trouve à 25 km à droite de la route prévue. "
            "Lors de la mise en palier, la projection prolonge la montée et surestime "
            "l'altitude de 1 458 m à deux minutes.",
            "",
            "![Virage et mise en palier sur deux vols simulés](cv/examples.png)",
        ]
    lines += [
        "",
        L(
            "## Pendant les manœuvres (virage > 0,5 °/s ou |vz| > 2,5 m/s)",
            "## During manoeuvres (turn > 0.5 °/s or |vz| > 2.5 m/s)",
        ),
        "",
        L(
            "| Horizon | Échantillons | CV moy. | CTRV moy. | GBM moy. | GBM vs CV |",
            "| Horizon | Samples | CV mean | CTRV mean | GBM mean | GBM vs CV |",
        ),
        "|---|---|---|---|---|---|",
    ]
    for r in result["trajectory_manoeuvring"]:
        lines.append(
            f"| {r['h']:.0f} s | {r['n']} | {r['cv_mean']:.0f} | {r['ctrv_mean']:.0f} | "
            f"{r['gbm_mean']:.0f} | {pct(r['gbm_mean'], r['cv_mean'])} |"
        )
    lines += [
        "",
        L("## Erreur verticale moyenne (m)", "## Mean vertical error (m)"),
        "",
        "| Horizon | CV | GBM |",
        "|---|---|---|",
    ]
    for r in result["trajectory"]:
        lines.append(f"| {r['h']:.0f} s | {r['cv_z_mean']:.0f} | {r['gbm_z_mean']:.0f} |")
    if "coverage" in result:
        lines += [
            "",
            L("## Calibration de l'incertitude (SW-095)", "## Uncertainty calibration (SW-095)"),
            "",
            L(
                "Part des positions réelles comprises dans l'intervalle p10-p90 prévu "
                "(objectif : 80 %). Quantiles LightGBM ajustés par une correction conforme "
                "calculée sur le jour de validation.",
                "Share of the actual positions that fall inside the predicted p10-p90 interval "
                "(target: 80%). LightGBM quantiles adjusted by a conformal correction computed "
                "on the validation day.",
            ),
            "",
            L(
                "| Horizon | Le long de la route | En travers | Vertical |",
                "| Horizon | Along track | Cross track | Vertical |",
            ),
            "|---|---|---|---|",
        ]
        for r in result["coverage"]:
            lines.append(
                f"| {r['h']:.0f} s | {r['cov_ra']:.0%} | {r['cov_rc']:.0%} | {r['cov_rz']:.0%} |"
            )
        if result.get("vertical_calibration") == "relative":
            lines += [
                "",
                L(
                    "La calibration verticale ajuste la demi-largeur par un facteur propre à "
                    "chaque horizon. La demi-largeur avant correction vaut au moins un mètre.",
                    "Vertical calibration scales the half-width at each horizon. The unscaled "
                    "half-width has a one-metre floor.",
                ),
            ]
        elif all(r["cov_rz"] > 0.85 for r in result["coverage"]):
            lines += [
                "",
                L(
                    "La couverture verticale dépasse 85 % à tous les horizons. Les nombreux "
                    "résidus nuls en palier limitent la précision de la correction additive.",
                    "Vertical coverage exceeds 85% at every horizon. Many zero residuals in "
                    "level flight limit the precision of the additive correction.",
                ),
            ]
    lines += render_errors(result.get("errors", []), lang)
    lines += render_load(load or [], lang)
    lines += [
        "",
        L("## Limites", "## Limitations"),
        "",
        L(
            "- Ces chiffres viennent du **trafic synthétique** (`sepwatch simulate`) : ils "
            "valident la méthode et le code, pas la performance sur du trafic réel. Le modèle "
            "apprend en partie la dynamique du simulateur (montées, mises en palier, virages "
            "aux points de route).",
            "- These figures come from **synthetic traffic** (`sepwatch simulate`): they "
            "validate the method and the code, not the performance on real traffic. The model "
            "partly learns the simulator's dynamics (climbs, level-offs, turns at waypoints).",
        ),
        L(
            "- Les vrais résultats viendront des données OpenSky enregistrées "
            "(`sepwatch record`), avec exactement les mêmes commandes.",
            "- Real results will come from recorded OpenSky data (`sepwatch record`), with "
            "exactly the same commands.",
        ),
        L(
            "- CTRV fait plus de fausses alertes que CV : prolonger un virage en cours se "
            "trompe souvent, car les virages du simulateur (et du réel) s'arrêtent à un cap "
            "précis.",
            "- CTRV raises more false alerts than CV: extending a turn in progress is often "
            "wrong, because turns in the simulator (and in reality) end on a precise heading.",
        ),
        "",
    ]
    return "\n".join(lines)


def render_errors(errors: list[dict[str, Any]], lang: str = "fr") -> list[str]:
    """Error analysis section (SW-099)."""
    if not errors:
        return []

    def L(fr: str, en: str) -> str:
        return en if lang == "en" else fr

    def cause(k: str) -> str:
        return CAUSES_EN.get(k, k) if lang == "en" else k

    by = {e["predictor"]: e for e in errors}
    causes = sorted(
        {k for e in errors for k in e["causes"]},
        key=lambda k: -by["cv"]["causes"].get(k, 0) if "cv" in by else 0,
    )
    lines = [
        "",
        L("## Analyse des erreurs (SW-099)", "## Error analysis (SW-099)"),
        "",
        L(
            "Pour chaque fausse alerte, on compare l'état des deux avions au moment de l'alerte "
            "et à l'heure du CPA prévu. La cause est la première qui s'applique : virage de "
            "plus de 15°, variation du taux vertical de plus de 2,5 m/s (mise en palier, début "
            "de descente), variation de vitesse de plus de 10 m/s, piste terminée avant le CPA "
            "(atterrissage ou sortie de zone), et sinon géométrie limite (la paire passe juste "
            "au-delà des minima).",
            "For each false alert, the state of both aircraft is compared between the moment of "
            "the alert and the predicted CPA time. The cause is the first one that applies: a "
            "turn of more than 15°, a vertical rate change of more than 2.5 m/s (level-off, "
            "start of descent), a speed change of more than 10 m/s, a track that ended before "
            "the CPA (landing or leaving the area), and otherwise borderline geometry (the pair "
            "passes just outside the minima).",
        ),
        "",
        L("| Cause | ", "| Cause | ") + " | ".join(e["predictor"].upper() for e in errors) + " |",
        "|---|" + "---|" * len(errors),
    ]
    for k in causes:
        lines.append(
            f"| {cause(k)} | " + " | ".join(str(e["causes"].get(k, 0)) for e in errors) + " |"
        )
    lines.append("| **total** | " + " | ".join(str(e["false_alerts"]) for e in errors) + " |")
    g = by.get("gbm")
    if g:
        lines += [
            "",
            L(
                f"### Les {len(g['worst'])} pires fausses alertes du GBM",
                f"### The {len(g['worst'])} worst GBM false alerts",
            ),
            "",
            L(
                "Classées par niveau (STCA d'abord) puis par distance minimale prévue : ce sont "
                "les prédictions les plus sûres d'elles qui se sont trompées.",
                "Sorted by level (STCA first) then by predicted minimum distance: these are the "
                "most confident predictions that turned out wrong.",
            ),
            "",
            L(
                "| Paire | Niveau | Distance prévue | CPA prévu dans | Distance réelle min. "
                "| Écart vertical | Cause |",
                "| Pair | Level | Predicted distance | Predicted CPA in | Actual min. distance "
                "| Vertical gap | Cause |",
            ),
            "|---|---|---|---|---|---|---|",
        ]
        for w in g["worst"]:
            obs = "n/a" if w["observed_min_h_nm"] is None else f"{w['observed_min_h_nm']:.1f} NM"
            dv = "n/a" if w["observed_v_ft"] is None else f"{w['observed_v_ft']:.0f} ft"
            lines.append(
                f"| {w['callsigns']} | {w['level'].upper()} | {w['pred_d_min_nm']:.1f} NM | "
                f"{w['pred_t_cpa_s']} s | {obs} | {dv} | {cause(w['cause'])} |"
            )
        missed = g["missed"]
        lines += [
            "",
            L("### Conflits manqués", "### Missed conflicts"),
            "",
            L("Aucun conflit manqué sur les jours de test.", "No missed conflict on the test days.")
            if not missed
            else L(
                f"{len(missed)} conflit(s) sans alerte préalable : " + ", ".join(missed) + ".",
                f"{len(missed)} conflict(s) without a prior alert: " + ", ".join(missed) + ".",
            ),
        ]
    lines += [
        "",
        L(
            "**Lecture.** La plupart des fausses alertes viennent de manœuvres que rien ne "
            "laissait prévoir au moment de l'alerte : un virage à un point de route, une mise "
            "en palier avant le niveau de l'autre avion. Le GBM en élimine une partie, celles "
            "qu'annoncent la phase de vol et la position (approche, montée initiale). Les "
            "autres demandent une information que l'ADS-B ne donne pas : la route du plan de "
            "vol et le niveau autorisé (sélectionné au pilote automatique, disponible en "
            "Mode S EHS mais pas dans OpenSky `/states`).",
            "**Reading.** Most false alerts come from manoeuvres that nothing foretold at the "
            "time of the alert: a turn at a waypoint, a level-off before the other aircraft's "
            "level. The GBM removes some of them, those that the flight phase and the position "
            "announce (approach, initial climb). The others need information that ADS-B does "
            "not carry: the flight plan route and the cleared level (selected on the autopilot, "
            "available in Mode S EHS but not in OpenSky `/states`).",
        ),
    ]
    return lines


def render_load(rows: list[dict[str, Any]], lang: str = "fr") -> list[str]:
    """Load test section (SW-082), from docs/loadtest.json written by `sepwatch bench`."""
    if not rows:
        return []

    def L(fr: str, en: str) -> str:
        return en if lang == "en" else fr

    lines = [
        "",
        L("## Test de charge (SW-082)", "## Load test (SW-082)"),
        "",
        L(
            "`sepwatch bench` : ciel synthétique (caps aléatoires, niveaux semi-circulaires, "
            "30 % d'avions en évolution, sans déconfliction), un cycle toutes les 10 s "
            "simulées. Durées en millisecondes sur la machine de développement (Apple Silicon, "
            "8 cœurs). Le trafic réel dans la zone est de l'ordre de 150 avions à la pointe.",
            "`sepwatch bench`: synthetic sky (random headings, semicircular levels, 30% of the "
            "aircraft changing level, no deconfliction), one cycle every 10 simulated seconds. "
            "Durations in milliseconds on the development machine (Apple Silicon, 8 cores). "
            "Real traffic in the area is around 150 aircraft at the peak.",
        ),
        "",
        L(
            "| Avions | Prédicteur | Alertes | Suivi | Prédiction | Détection | Cycle p50 "
            "| Cycle p95 |",
            "| Aircraft | Predictor | Alerts | Tracking | Prediction | Detection | Cycle p50 "
            "| Cycle p95 |",
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        name = r["predictor"].upper().replace(">=", " ≥ ")
        lines.append(
            f"| {r['aircraft']} | {name} | {r['alerts_mean']:.0f} | {r['track_p50']:.0f} | "
            f"{r['predict_p50']:.0f} | {r['detect_p50']:.0f} | {r['total_p50']:.0f} | "
            f"{r['total_p95']:.0f} |"
        )
    lines += [
        "",
        L(
            "Avec une trajectoire nominale (CV ou GBM), le cycle reste sous la seconde jusqu'à "
            "1500 avions. Le mode probabiliste coûte surtout en détection : le Monte-Carlo est "
            "fait sur chaque paire qui peut atteindre le seuil, et leur nombre croît comme le "
            "carré de la densité. Il tient largement dans le cycle de 10 s au trafic réel "
            "(environ 0,1 s), mais pas à 1500 avions ; il faudrait alors une approximation "
            "gaussienne analytique au lieu des tirages, ou ne recalculer la probabilité que "
            "pour les paires qui changent.",
            "With a nominal trajectory (CV or GBM), the cycle stays under one second up to 1500 "
            "aircraft. The probabilistic mode costs mostly in detection: the Monte Carlo runs "
            "on every pair that can reach the threshold, and their number grows with the "
            "square of the density. It fits well within the 10 s cycle at real traffic levels "
            "(about 0.1 s) but not at 1500 aircraft; that would call for an analytic Gaussian "
            "approximation instead of draws, or recomputing the probability only for the pairs "
            "that change.",
        ),
    ]
    return lines
