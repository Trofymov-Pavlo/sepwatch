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
- **Uncertainty**: quantile models (p10/p90), calibrated with a conformal correction (horizontal coverage of 79–80% for a target of 80%), give an uncertainty corridor drawn on the display.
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

### Continuous recording on a VPS

Set both OpenSky credentials and `SEPWATCH_NTFY_URL` in `backend/.env`. Use the full HTTPS URL of a topic you subscribe to. For a protected topic, set `SEPWATCH_NTFY_TOKEN` to a publishing token. Run the recorder independently of the demo from the repository root.

```bash
docker compose -p sepwatch-record --env-file backend/.env -f compose.record.yml up -d --build
docker compose -p sepwatch-record --env-file backend/.env -f compose.record.yml logs -f
```

Parquet files persist in `backend/data/raw` on the host. Monitor disk usage as files are never automatically deleted. Every minute, the watchdog checks when the recorder last accepted a valid position. After an hour of silence, including at startup, it sends one notification per outage and retries failed deliveries. It runs independently of the recorder. Detecting a VPS outage requires external monitoring.

The `daily` service compacts completed UTC days into `backend/data/processed/daily/date=YYYY-MM-DD/traffic.parquet`. It checks for missing or updated days at startup and hourly. Raw files are retained.

### Optional TimescaleDB archive

To store reports, confirmed tracks, alerts and events, set `DB_PASSWORD` and `DB_WRITER_PASSWORD` in the root `.env` to separate random hex values (run `openssl rand -hex 24` twice). Keep them after initializing the volume. PostgreSQL exposes no host port. The backend uses the restricted `sepwatch_writer` role.

```bash
make migrate
docker compose -f docker-compose.yml -f compose.db.yml up -d --build
make db-test
```

The last command uses the separate `sepwatch-db-test` project, runs migrations twice, checks policies and measures commits for 10,000 reports with tracks and alert events. The target is 5,000 reports/s. Compression after 7 days and retention for 90 days use observation and event timestamps, so older replays may expire quickly. Summary tables and Parquet files are outside these policies.

The server queues up to 32 cycles. A full queue drops the incoming cycle. A failed transaction loses its cycle and the next cycle reconnects. See `database` in `/api/stats` for queued, written, failed and dropped cycles. Rewinding the replay starts a new session.

### Read-only HTTPS demo

Point a DNS hostname to a Docker Compose server with TCP ports 80 and 443 open. Replace the example hostname.

```bash
SITE_ADDRESS=demo.example.org docker compose -p sepwatch-demo -f compose.demo.yml up -d --build
```

Caddy manages certificates and rejects writes. The two-hour synthetic sample loops at 10× speed. Visitors can explore tracks and statistics. The demo containers receive no OpenSky credentials.

### Try the compact model

From the repository root, run `SEPWATCH_MODEL_DIR=/app/models/compact docker compose up --build`. Without Docker, run `SEPWATCH_MODEL_DIR=../models/compact uv run --extra ml sepwatch serve` from `backend/`. The demo weights remain the default. The compact profile achieves a mean five-minute horizontal error of 3,895 m against 4,972 m for constant velocity on the two synthetic test days. [Full evaluation](docs/compact/EVALUATION.en.md) · [Latency measurements](docs/compact/latency.json).

### Prepare a replay sample

Run `uv run sepwatch sample data/raw` from `backend/`. The command finds a dense two-hour window of airborne reports with no gaps over two minutes. It removes callsigns and squawks and assigns each ICAO address a fresh pseudonym per export. Trajectories may still identify flights. The output stays local at `data/processed/sample/traffic.parquet`. Existing files and exports of 20 MB or more are rejected. Replay the sample with `uv run --extra ml sepwatch serve --replay data/processed/sample`.

### Reproduce the CPU GRU experiment

After building the nine-day synthetic dataset, run `uv run --extra ml --with torch==2.15.0 python train_gru.py` from `backend/`. The script checks the split and CV baseline, then exports `data/processed/gru.pt`, `gru.npz` and `gru.json`. Input is five chronological samples of 20 features per track. Output is ten along-track, cross-track and vertical residual triplets in metres. See the [benchmark](docs/EVALUATION.en.md#gru-and-lightgbm-on-the-same-tracks).

## ML pipeline

```bash
cd backend
for i in 1 2 3 4 5 6 7 8 9; do
  uv run sepwatch simulate --out "data/processed/sim/day$i" --seed "$i" --hours 2 --conflicts 24
done
uv run sepwatch ml build-dataset data/processed/sim/day[1-9]
uv run --extra ml sepwatch ml train-compact --train-days day1,day2,day3,day4,day5,day6 --val-days day7
uv run --extra ml sepwatch ml evaluate data/processed/sim/day8 data/processed/sim/day9 \
  --model data/processed/compact-model/gbm --gru ../models/gru.npz \
  --out data/processed/compact-report/evaluation.json
uv run --extra ml sepwatch ml benchmark-compact --model data/processed/compact-model
```

Use `--model ../models/gbm` to reproduce the reference results. The `ml train` and `ml train-quantiles` commands train that profile on the same day split. After injecting encounters into recordings with `ml inject`, rebuild the dataset from the modified days before evaluating.

`sepwatch bench` measures the cycle time from 150 to 1500 aircraft. `docker compose --profile monitoring up` adds Prometheus and a Grafana dashboard (http://localhost:3000).

The training / validation / test split is made **by day**, so that points of the same flight never end up on both sides. The features are computed by **the same code** offline and online (tested).

## Limitations

- The current results come from the bundled **simulator** (plausible Swiss traffic, deconflicted the way a controller would, with injected conflicts). They validate the method, not the real-world performance. The same commands will apply to recorded OpenSky data.
- ADS-B only: no flight plans, no radar, incomplete coverage at low altitude.
- Minima of 5 NM / 1000 ft (with a 200 ft vertical tolerance). Per-zone minima (for example 3 NM in a TMA) are possible with a GeoJSON file (`SEPWATCH_ZONES_PATH`); the bundled `backend/data/zones/swiss_tma_demo.geojson` holds illustrative 20 NM circles around Geneva and Zurich, **not the official TMAs**. The results above are obtained without zones.

## Stack

Python 3.12 · FastAPI · numpy / scipy · pyproj · polars · LightGBM · Prometheus · React · TypeScript · MapLibre · deck.gl · Docker · GitHub Actions
