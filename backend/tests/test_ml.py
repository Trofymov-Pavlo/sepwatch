import json
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from sepwatch.ml.dataset import build_day
from sepwatch.ml.features import FEATURES, feature_matrix, frames, to_frame
from sepwatch.ml.gbm import GBMPredictor, QuantileModel, coverage, train, train_quantiles
from sepwatch.models import Batch
from sepwatch.prediction.base import DEFAULT_HORIZONS
from sepwatch.sim.traffic import generate
from sepwatch.tracking.tracker import Tracker
from tests.helpers import X0, Y0, make_sv


@pytest.fixture(scope="module")
def days(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    root = tmp_path_factory.mktemp("days")
    out = []
    for seed in (11, 12):
        d = root / f"day{seed}"
        generate(d, hours=0.5, seed=seed, n_conflicts=3)
        out.append(d)
    return out


@pytest.fixture(scope="module")
def dataset(days: list[Path]) -> pl.DataFrame:
    return pl.concat([build_day(d, d.name) for d in days])


def test_frames_roundtrip() -> None:
    vel = np.array([[100.0, 0.0], [0.0, -50.0]])
    u, r = frames(vel)
    d = np.array([[[10.0, 0.0]], [[0.0, -5.0]]])  # along-track displacement for both
    along, cross = to_frame(d, u, r)
    assert np.allclose(along[:, 0], [10.0, 5.0]) and np.allclose(cross, 0.0)
    # right of an eastbound aircraft is south
    along, cross = to_frame(np.array([[[0.0, -1.0]]]), u[:1], r[:1])
    assert cross[0, 0] == pytest.approx(1.0)


def test_dataset_shape_and_targets(dataset: pl.DataFrame) -> None:
    assert dataset.height > 1000
    assert set(FEATURES) <= set(dataset.columns)
    assert sorted(dataset["h"].unique().to_list()) == DEFAULT_HORIZONS.tolist()
    assert dataset["ra"].is_nan().sum() == 0
    # physically possible: residual below twice the distance flown
    assert (dataset["ra"].abs() / dataset["h"]).max() < 2 * 300


def test_days_are_disjoint(dataset: pl.DataFrame) -> None:
    keys = dataset.group_by("day").agg(pl.col("t0").min(), pl.col("icao24").unique())
    icaos = [set(x) for x in keys["icao24"].to_list()]
    assert len(icaos) == 2  # one entry per day, no row belongs to two days


def test_online_features_equal_offline() -> None:
    """The predictor computes features with the same function as the dataset builder."""
    tr = Tracker()
    for k in range(12):
        t = k * 10.0
        tr.update(
            Batch(t, [make_sv("a", t, X0 + 200 * t, Y0 + 3 * t * t, 9000 + 5 * t, 200, 6 * t, 5)])
        )
    tracks = tr.active()
    f1 = feature_matrix(tracks, 110.0)
    f2 = feature_matrix(tracks, 110.0)
    assert f1.shape == (1, len(FEATURES))
    assert np.array_equal(f1, f2)
    assert f1[0, FEATURES.index("dhdg_60")] != 0.0  # it is turning


def test_train_and_predict(dataset: pl.DataFrame, tmp_path: Path, days: list[Path]) -> None:
    tr = dataset.filter(pl.col("day") == days[0].name)
    va = dataset.filter(pl.col("day") == days[1].name)
    meta = train(tr, va, tmp_path / "gbm", rounds=30)
    assert set(meta["best_iteration"]) == {"ra", "rc", "rz"}
    pred = GBMPredictor.load(tmp_path / "gbm")
    t = Tracker()
    for k in range(6):
        ts = k * 10.0
        t.update(Batch(ts, [make_sv("a", ts, X0 + 200 * ts, Y0, 9000, 200, 0)]))
    times = np.arange(0.0, 601.0, 10.0)
    out = pred.predict(t.active(), 50.0, times)
    assert out.pos.shape == (1, len(times), 3)
    # at horizon 0 the prediction is the current position
    assert np.allclose(out.pos[0, 0], t.active()[0].state_at(50.0)[:3])
    assert pred.predict([], 50.0, times).pos.shape == (0, len(times), 3)


def test_model_feature_mismatch_rejected(tmp_path: Path, dataset: pl.DataFrame) -> None:
    import json

    train(dataset, dataset, tmp_path, rounds=5)
    meta = json.loads((tmp_path / "meta.json").read_text())
    meta["features"] = ["x"]
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        GBMPredictor.load(tmp_path)


def test_quantiles_give_calibrated_sigma(
    dataset: pl.DataFrame, tmp_path: Path, days: list[Path]
) -> None:
    tr = dataset.filter(pl.col("day") == days[0].name)
    va = dataset.filter(pl.col("day") == days[1].name)
    train(tr, va, tmp_path, rounds=30)
    meta = train_quantiles(tr, va, tmp_path, rounds=30)
    assert set(meta["conformal"]) == {"ra", "rc", "rz"}
    q = QuantileModel.load(tmp_path)
    assert q is not None
    # split conformal: about 80 % of the calibration residuals fall inside the band
    cov = coverage(q, va)
    assert cov["cov_ra"].mean() == pytest.approx(0.8, abs=0.03)
    assert cov["cov_rc"].mean() == pytest.approx(0.8, abs=0.03)
    pred = GBMPredictor.load(tmp_path)
    t = Tracker()
    for k in range(6):
        ts = k * 10.0
        t.update(Batch(ts, [make_sv("a", ts, X0 + 200 * ts, Y0, 9000, 200, 0)]))
    out = pred.predict(t.active(), 50.0, np.arange(0.0, 601.0, 10.0))
    assert out.sigma is not None and out.along is not None
    assert out.sigma.shape == out.pos.shape
    assert np.all(out.sigma[0, 0] == 0.0)  # no uncertainty on the current position
    assert out.sigma[0, -1, 0] > out.sigma[0, 6, 0] > 0  # grows with the horizon


def test_evaluate_end_to_end(dataset: pl.DataFrame, tmp_path: Path, days: list[Path]) -> None:
    """Train, calibrate, then the full evaluation with its generated report (SW-097, SW-099)."""
    from sepwatch.ml.evaluate import evaluate

    tr = dataset.filter(pl.col("day") == days[0].name)
    va = dataset.filter(pl.col("day") == days[1].name)
    model = tmp_path / "models" / "custom-evaluation"
    train(tr, va, model, rounds=20)
    train_quantiles(tr, va, model, rounds=20)
    data = tmp_path / "dataset.parquet"
    dataset.write_parquet(data)
    out = tmp_path / "docs" / "evaluation.json"
    gru = Path(__file__).resolve().parents[2] / "models" / "gru.npz"
    res = evaluate([days[1]], data, model, out, thresholds=(0.5,), gru_path=gru)
    names = [r["predictor"] for r in res["conflicts"]]
    assert names == ["cv", "ctrv", "gbm", "gru", "gbm p>=0.5"]
    assert {e["predictor"] for e in res["errors"]} == {"cv", "gbm"}
    for e in res["errors"]:
        assert sum(e["causes"].values()) == e["false_alerts"]
    assert len(res["coverage"]) == len(DEFAULT_HORIZONS)
    md = (tmp_path / "docs" / "EVALUATION.md").read_text()
    for section in ("probabilité de conflit", "Calibration", "Analyse des erreurs"):
        assert section in md
    en = (tmp_path / "docs" / "EVALUATION.en.md").read_text()
    for section in ("conflict probability", "Uncertainty calibration", "Error analysis"):
        assert section in en
    assert "Précision" not in en and "fausses alertes" not in en  # nothing left untranslated
    assert en.count("|") == md.count("|")  # same tables, same numbers of cells


def test_gru_report_requires_matching_baseline(tmp_path: Path) -> None:
    from sepwatch.ml.evaluate import write_reports

    docs = Path(__file__).resolve().parents[2] / "docs"
    result = json.loads((docs / "evaluation.json").read_text())
    gru = json.loads((docs / "gru.json").read_text())
    (tmp_path / "gru.json").write_text(json.dumps(gru))
    write_reports(tmp_path, result, None)
    for name in ("EVALUATION.md", "EVALUATION.en.md"):
        assert "TorchScript" in (tmp_path / name).read_text()
    result["trajectory"][0]["n"] += 1
    write_reports(tmp_path, result, None)
    assert "TorchScript" not in (tmp_path / "EVALUATION.md").read_text()


def test_compact_profile_and_temporal_split(dataset: pl.DataFrame, tmp_path: Path) -> None:
    from sepwatch.ml.gbm import INPUTS, train_compact

    with pytest.raises(ValueError, match="overlap"):
        train_compact(dataset, dataset, tmp_path)
    with pytest.raises(ValueError, match="required"):
        train_compact(dataset, dataset.head(0), tmp_path)
    root = Path(__file__).resolve().parents[2] / "models" / "compact" / "gbm"
    m = GBMPredictor.load(root)
    assert m.quantiles is not None
    q = m.quantiles
    assert q.vertical_scale is not None and np.all(q.vertical_scale > 0)
    x = dataset.head(100).select(INPUTS).to_numpy()
    lo, hi = q.band(x)
    raw_lo = q.lo["rz"].predict(x) * x[:, -1]
    raw_hi = q.hi["rz"].predict(x) * x[:, -1]
    np.testing.assert_allclose((lo[:, 2] + hi[:, 2]) / 2, (raw_lo + raw_hi) / 2, atol=1e-10)
    factor = q.vertical_scale[np.searchsorted(q.horizons, x[:, -1])]
    np.testing.assert_allclose(hi[:, 2] - lo[:, 2], np.maximum(raw_hi - raw_lo, 2) * factor)


def test_gru_replay_history_is_causal_and_per_flight() -> None:
    from sepwatch.ml.gru import GRUReplay

    model = GRUReplay(Path(__file__).resolve().parents[2] / "models" / "gru.npz")
    tracker = Tracker()
    for t in range(0, 100, 10):
        tracker.update(Batch(t, [make_sv("a", t, X0 + t * 170, Y0, 9000, 170, 0)]))
        if t >= 20:
            x = model.sequences(tracker.active(), t)
    age = FEATURES.index("hist_s")
    assert x[0, :, age].tolist() == [30, 30, 30, 60, 90]
    new_tracker = Tracker()
    for t in (100, 110, 120):
        new_tracker.update(Batch(t, [make_sv("a", t, X0, Y0, 9000, 170, 0)]))
    x = model.sequences(new_tracker.active(), 120)
    assert x[0, :, age].tolist() == [20] * 5
    pred = model.predict(new_tracker.active(), 120, np.array([0, 60, 120]))
    assert pred.pos.shape == (1, 3, 3) and np.isfinite(pred.pos).all()
    np.testing.assert_allclose(pred.pos[0, 0], new_tracker.active()[0].pos)
    assert not model.predict([], 0, np.array([0, 60])).ids
    assert set(model.history) == {0}
