"""SW-094: offline benchmark on the nine synthetic days. Run from backend/."""

import json
from copy import deepcopy
from pathlib import Path

import numpy as np
import polars as pl
import torch
from torch import Tensor, nn

from sepwatch.ml.features import FEATURES
from sepwatch.prediction.base import DEFAULT_HORIZONS

TARGETS = ("ra", "rc", "rz")
STEPS = 5
EPOCHS = 12


def sequences(df: pl.DataFrame) -> tuple[Tensor, Tensor]:
    """Group available targets at each t0. Never carry history across a track reset."""
    rows = df.sort("day", "icao24", "t0", "h")
    keys = rows.select("day", "icao24", "t0")
    first = keys.to_struct("key").is_first_distinct().to_numpy()
    samples = rows.filter(first)
    t = samples["t0"].to_numpy()
    reset = samples.select("day", "icao24").to_struct("key").is_first_distinct().to_numpy().copy()
    reset[1:] |= (np.diff(t) != 30) | (samples["hist_s"].to_numpy()[1:] < 30)
    idx = np.arange(len(t))
    # Repeat the earliest available observation on short tracks.
    history = np.maximum(
        idx[:, None] - np.arange(STEPS - 1, -1, -1), np.maximum.accumulate(idx * reset)[:, None]
    )
    x = samples.select(FEATURES).to_numpy().astype("f")[history]
    y = np.full((len(t), len(DEFAULT_HORIZONS), 3), np.nan, dtype="f")
    h = rows["h"].to_numpy()
    if not np.isin(h, DEFAULT_HORIZONS).all():
        raise ValueError("unexpected horizon")
    y[first.cumsum() - 1, np.searchsorted(DEFAULT_HORIZONS, h)] = rows.select(TARGETS).to_numpy()
    return torch.from_numpy(x), torch.from_numpy(y)


class ResidualGRU(nn.Module):
    """Raw features [N,5,20] -> aircraft-frame residuals in metres [N,10,3]."""

    def __init__(self, x: Tensor):
        super().__init__()
        self.register_buffer("mean", x[:, -1].mean(0))
        self.register_buffer("scale", x[:, -1].std(0, unbiased=False).clamp_min(1e-5))
        self.register_buffer("h", torch.tensor(DEFAULT_HORIZONS, dtype=torch.float32)[:, None])
        self.gru = nn.GRU(len(FEATURES), 48, batch_first=True)
        self.head = nn.Linear(48, len(DEFAULT_HORIZONS) * 3)

    def forward(self, x: Tensor) -> Tensor:
        _, hidden = self.gru((x - self.mean) / self.scale)
        return self.head(hidden[-1]).reshape(-1, self.h.size(0), 3) * self.h


def loss(model: ResidualGRU, x: Tensor, y: Tensor) -> Tensor:
    error = (model(x) - y.nan_to_num()) / model.h
    valid = y.isfinite()
    return (error.abs() * valid).sum() / valid.sum()


def export_weights(model: nn.Module, path: Path) -> None:
    arrays = {key: value.detach().cpu().numpy() for key, value in model.state_dict().items()}
    np.savez_compressed(path, features=FEATURES, **arrays)


def main() -> None:
    torch.manual_seed(94)
    torch.set_num_threads(3)
    path = Path("../models/gbm")
    meta = json.loads((path / "meta.json").read_text())
    data = pl.scan_parquet("data/processed/dataset.parquet")
    test_days = ["day8", "day9"]
    train, val = meta["train_days"], meta["val_days"]
    if set(train) & set(val) or set(train + val) & set(test_days):
        raise ValueError("overlapping days")

    def read(days: list[str]) -> pl.DataFrame:
        return data.filter(pl.col("day").is_in(days)).collect()

    x, y = sequences(read(train))
    vx, vy = sequences(read(val))
    model = ResidualGRU(x)
    opt = torch.optim.Adam(model.parameters(), lr=0.005)
    best = float("inf")
    for epoch in range(1, EPOCHS + 1):
        for batch in torch.randperm(len(x)).split(1024):
            opt.zero_grad()
            loss(model, x[batch], y[batch]).backward()
            opt.step()
        with torch.no_grad():
            score = loss(model, vx, vy).item()
        print(epoch, score, flush=True)
        if score < best:
            best, chosen, checkpoint = score, epoch, deepcopy(model.state_dict())
    model.load_state_dict(checkpoint)
    out = Path("data/processed/gru.pt")
    torch.jit.script(model.eval()).save(str(out))
    exported = torch.jit.load(str(out))
    export_weights(model, out.with_suffix(".npz"))
    test = read(test_days)
    tx, ty = sequences(test)
    with torch.no_grad():
        pred = exported(tx)
        torch.testing.assert_close(pred, model(tx))
    # Keep PyTorch and LightGBM OpenMP runtimes in separate processes on macOS.
    baseline = json.loads(Path("../docs/evaluation.json").read_text())
    if baseline["test_days"] != test_days:
        raise ValueError("regenerate the day8/day9 evaluation first")
    by_h = {r["h"]: r for r in baseline["trajectory"]}
    cv = np.hypot(test["ra"].to_numpy(), test["rc"].to_numpy())
    errors = torch.linalg.vector_norm((pred - ty)[:, :, :2], dim=2).numpy()
    metrics = []
    for i, h in enumerate(DEFAULT_HORIZONS):
        rows = test["h"].to_numpy() == h
        reference = by_h[h]
        if rows.sum() != reference["n"] or not np.isclose(cv[rows].mean(), reference["cv_mean"]):
            raise ValueError("test data differ from evaluation.json")
        assert rows.sum() == np.isfinite(errors[:, i]).sum()
        metrics.append(
            dict(
                h=int(h),
                n=int(rows.sum()),
                gbm_m=reference["gbm_mean"],
                gru_m=float(np.nanmean(errors[:, i])),
            )
        )
    report = dict(
        train=train,
        val=val,
        test=test_days,
        seed=94,
        epoch=chosen,
        epochs=EPOCHS,
        parameters=sum(p.numel() for p in model.parameters()),
        torch=torch.__version__,
        features=FEATURES,
        metrics=metrics,
    )
    out.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n")
    print(metrics)


if __name__ == "__main__":
    main()
