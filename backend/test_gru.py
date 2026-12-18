"""Optional CPU tests, isolated from the LightGBM test process."""

from pathlib import Path

import numpy as np
import polars as pl
import torch

from sepwatch.ml.gru import GRUReplay
from train_gru import FEATURES, ResidualGRU, export_weights, loss, sequences


def test_history_boundaries_and_masked_targets(tmp_path: Path) -> None:
    records = []
    for value, (day, code, t, age) in enumerate(
        [
            ("d1", "a", 0, 0),
            ("d1", "a", 30, 30),
            ("d1", "a", 90, 90),
            ("d1", "a", 120, 10),
            ("d1", "b", 150, 100),
            ("d2", "b", 180, 130),
        ]
    ):
        row = dict.fromkeys(FEATURES, float(value))
        row["hist_s"] = float(age)
        records.append(dict(row, day=day, icao24=code, t0=t, h=30, ra=1, rc=2, rz=3))
    records.append(dict(records[0], h=60, ra=7))
    x, y = sequences(pl.DataFrame(records[::-1]))
    assert x.shape == (6, 5, 20)
    assert x[1, :, 0].tolist() == [0, 0, 0, 0, 1]
    for i in [0, 2, 3, 4, 5]:
        assert x[i, :, 0].tolist() == [i] * 5
    assert y[0, 2, 0] == 7
    assert torch.isnan(y[1, 2]).all()
    model = ResidualGRU(x)
    loss(model, x, y).backward()
    assert all(p.grad is not None and p.grad.isfinite().all() for p in model.parameters())
    output = tmp_path / "model.pt"
    torch.jit.script(model).save(str(output))
    torch.testing.assert_close(torch.jit.load(str(output))(x), model(x))


def test_exported_replay_matches_torch(tmp_path: Path) -> None:
    torch.manual_seed(94)
    x = torch.randn(32, 5, len(FEATURES))
    model = ResidualGRU(x).eval()
    path = tmp_path / "weights.npz"
    export_weights(model, path)
    replay = GRUReplay(path)
    with torch.inference_mode():
        expected = model(x).numpy()
    np.testing.assert_allclose(
        replay.residuals(x.numpy().astype(float)), expected, rtol=1e-5, atol=1e-3
    )
