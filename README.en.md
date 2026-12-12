# SepWatch

[![CI](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml)

*[Version française](README.md)*

**Real-time air traffic conflict detection over Switzerland, with machine-learning trajectory prediction.**

SepWatch tracks aircraft from ADS-B data (OpenSky Network) and predicts their trajectories. It raises an alert when two aircraft are going to lose the separation minima (5 NM and 1000 ft): from 0 to 2 minutes ahead (STCA) and from 2 to 10 minutes ahead (MTCD). A LightGBM model corrects the linear extrapolation and cuts false alerts.

> Personal learning project. **Not for operational use.**

![SepWatch demo: an alert appears, turns into STCA, then LightGBM is compared with constant velocity](docs/demo.gif)

*Replay of synthetic traffic. At the same instant, 5 alerts with LightGBM and P(conflict) ≥ 0.5, against 9 with linear extrapolation. The figures over all the test days are below.*

## Results

On test days never seen during training (synthetic traffic, see the limitations below):

| Predictor | Recall | False alerts / h | Mean error at 2 min | Mean error at 2 min, manoeuvring |
|---|---|---|---|---|
| Constant velocity (CV) | 100% | 67 | 911 m | 1360 m |
| Constant turn (CTRV) | 100% | 78 | 1192 m | 2405 m |
| **LightGBM (residuals)** | **100%** | **51 (−24%)** | **623 m (−32%)** | **403 m (−70%)** |
| **LightGBM + P(conflict) ≥ 0.5** | **100%** | **20 (−70%)** | same | same |

With the conflict probability the alert comes a little later: 6 min 20 s before the loss of separation (median), against 8 min 10 s with CV. The threshold sets the trade-off between false alerts and warning time.

Details, errors at each horizon and limitations: [docs/EVALUATION.en.md](docs/EVALUATION.en.md).

## How it works

```
OpenSky / replay ─► cleaning ─► 3D Kalman (LV95) ─► prediction (CV / CTRV / GBM)
                                                          │
          radar display ◄─ WebSocket ◄─ alerts (hysteresis) ◄─ exact CPA per segment
```

- **Ingestion**: OpenSky OAuth2 client with a daily credit budget and adaptive polling (more frequent at peak hours). 429/5xx errors are handled with backoff.
- **Tracking**: 3D constant-velocity Kalman filter in the Swiss **LV95** plane (EPSG:2056), with the meridian convergence corrected on headings.
- **Prediction**: linear extrapolation, constant turn, or LightGBM. The model predicts the residual of the linear extrapolation in the aircraft frame (along track and cross track).
- **Uncertainty**: quantile models (p10/p90), calibrated with a conformal correction (measured coverage: 79–80% for a target of 80%), give an uncertainty corridor drawn on the display.
- **Conflict probability**: Monte Carlo over the uncertain trajectories (200 draws per pair, shared draws so a replay is deterministic), with an alert above a threshold.
- **Detection**: KD-tree pre-filter, then an **exact** computation of the loss of separation between two samples (quadratic inequality horizontally, linear vertically). No conflict is missed between two time steps.
- **Alerts**: confirmed over 2 cycles and resolved over 3, to avoid flickering. MTCD turns into STCA within the same alert; acknowledgement; ground truth computed afterwards (true or false alert).
- **Replay**: live and replay go through exactly the same pipeline. A demo can be run at any time, and evaluation happens under real conditions.
- **Interface**: React, MapLibre and deck.gl; leader lines, labels, conflict links, CPA point, alert list, replay bar, predictor switch on the fly, and an overlay of the paths predicted by two predictors for a selected aircraft (solid and dashed, gap at 2 and 5 min). A statistics page shows the aircraft tracked, the pairs in alert and the outcome of the alerts per predictor.

Full architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (in French). Backlog: [docs/BACKLOG.md](docs/BACKLOG.md) (in French).

## Run the demo

**With Docker** (replay mode, no account needed):

```bash
docker compose up --build
# then http://localhost:8080
```

**In development**:

```bash
cd backend && uv sync --extra ml && uv run sepwatch serve --replay data/sample
cd web && npm install && npm run dev        # http://localhost:5173
```

The GIF above is regenerated with `uv run scripts/record_demo.py` (needs Google Chrome and `npm install` in `web/`).

## Real data (OpenSky)

1. Create an API client in your OpenSky account, then copy `.env.example` to `backend/.env` and fill it in.
2. Record the traffic (leave it running for several days):
   ```bash
   cd backend && uv run sepwatch record        # data/raw/date=.../hour=.../*.parquet
   ```
3. Live: `uv run sepwatch serve --mode live`.

## ML pipeline

```bash
cd backend
uv run sepwatch simulate --out data/processed/sim/day1 --seed 1   # or OpenSky days
uv run sepwatch ml build-dataset data/processed/sim/day*
uv run sepwatch ml train --train-days day1,...,day6 --val-days day7
uv run sepwatch ml train-quantiles --train-days day1,...,day6 --val-days day7
uv run sepwatch ml evaluate data/processed/sim/day8 data/processed/sim/day9
# conflicts injected by time-shifting recorded flights (for real data)
uv run sepwatch ml inject data/raw/date=2026-12-20 data/raw/date=2026-12-21
uv run sepwatch ml evaluate data/processed/injected/date=2026-12-20 data/processed/injected/date=2026-12-21
```

`sepwatch bench` measures the cycle time from 150 to 1500 aircraft. `docker compose --profile monitoring up` adds Prometheus and a Grafana dashboard (http://localhost:3000).

The training / validation / test split is made **by day**, so that points of the same flight never end up on both sides. The features are computed by **the same code** offline and online (tested).

## Limitations

- The current results come from the bundled **simulator** (plausible Swiss traffic, deconflicted the way a controller would, with injected conflicts). They validate the method, not the real-world performance. The same commands will apply to recorded OpenSky data.
- ADS-B only: no flight plans, no radar, incomplete coverage at low altitude.
- Minima of 5 NM / 1000 ft (with a 200 ft vertical tolerance). Per-zone minima (for example 3 NM in a TMA) are possible with a GeoJSON file (`SEPWATCH_ZONES_PATH`); the bundled `backend/data/zones/swiss_tma_demo.geojson` holds illustrative 20 NM circles around Geneva and Zurich, **not the official TMAs**. The results above are obtained without zones.

## Stack

Python 3.12 · FastAPI · numpy / scipy · pyproj · polars · LightGBM · Prometheus · React · TypeScript · MapLibre · deck.gl · Docker · GitHub Actions
