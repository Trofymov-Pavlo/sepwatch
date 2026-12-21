import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from sepwatch.config import Settings
from sepwatch.ingest.auth import AuthError, TokenProvider
from sepwatch.ingest.budget import CreditBudget, credit_cost
from sepwatch.ingest.cleaning import Cleaner
from sepwatch.ingest.opensky import OpenSkySource, parse_states
from sepwatch.ingest.replay import ReplaySource
from sepwatch.models import Batch, StateVector
from sepwatch.storage.parquet import ParquetRecorder, frame_to_batches, read_dir

API = "https://opensky-network.org/api"
TOKEN = "https://auth.example/token"

SAMPLE = {
    "time": 1_765_000_000,
    "states": [
        # icao24, callsign, country, time_position, last_contact, lon, lat, baro_alt,
        # on_ground, velocity, true_track, vertical_rate, sensors, geo_alt, squawk, spi, source
        [
            "4b1806",
            "SWR123  ",
            "Switzerland",
            1_764_999_998,
            1_764_999_999,
            8.5,
            47.4,
            10668.0,
            False,
            230.0,
            90.0,
            0.0,
            None,
            10900.0,
            "1000",
            False,
            0,
        ],
        [
            "3c6444",
            None,
            "Germany",
            None,
            1_764_999_990,
            7.0,
            46.5,
            None,
            False,
            None,
            None,
            None,
            None,
            9000.0,
            None,
            False,
            0,
        ],
        [
            "abcdef",
            "NOPOS",
            "X",
            1,
            1,
            None,
            None,
            1.0,
            False,
            1.0,
            1.0,
            1.0,
            None,
            1.0,
            None,
            False,
            0,
        ],
    ],
}


def sv(
    icao: str = "a",
    t: float = 100.0,
    lat: float = 46.5,
    lon: float = 7.0,
    alt: float | None = 10_000.0,
    ground: bool = False,
) -> StateVector:
    return StateVector(icao, "CS", t, lat, lon, alt, alt, 200.0, 90.0, 0.0, ground, last_contact=t)


# ---------------------------------------------------------------- parsing
def test_parse_states_maps_all_fields() -> None:
    b = parse_states(SAMPLE)
    assert b.t == 1_765_000_000
    assert len(b.states) == 2  # the one without position is dropped
    s = b.states[0]
    assert s.icao24 == "4b1806" and s.callsign == "SWR123"
    assert (s.lat, s.lon, s.baro_alt_m, s.geo_alt_m) == (47.4, 8.5, 10668.0, 10900.0)
    assert (s.gs_ms, s.track_deg, s.vrate_ms, s.squawk) == (230.0, 90.0, 0.0, "1000")
    s2 = b.states[1]
    assert s2.callsign is None and s2.baro_alt_m is None and s2.alt_m == 9000.0
    assert s2.t == 1_764_999_990  # falls back to last_contact


def test_parse_empty_states() -> None:
    assert parse_states({"time": 1, "states": None}).states == []


# ---------------------------------------------------------------- auth
@respx.mock
async def test_token_cached_and_refreshed() -> None:
    route = respx.post(TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "abc", "expires_in": 1800})
    )
    async with httpx.AsyncClient() as c:
        tp = TokenProvider(c, TOKEN, "id", "secret")
        assert await tp.token() == "abc"
        assert await tp.token() == "abc"
        assert route.call_count == 1
        tp.invalidate()
        await tp.token()
        assert route.call_count == 2


@respx.mock
async def test_token_expired_triggers_refresh() -> None:
    route = respx.post(TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "abc", "expires_in": 30})
    )
    async with httpx.AsyncClient() as c:
        tp = TokenProvider(c, TOKEN, "id", "secret", refresh_margin_s=60)
        await tp.token()
        await tp.token()  # expires_in < margin -> always considered expired
        assert route.call_count == 2


@respx.mock
async def test_token_refused() -> None:
    respx.post(TOKEN).mock(return_value=httpx.Response(401, json={}))
    async with httpx.AsyncClient() as c:
        tp = TokenProvider(c, TOKEN, "id", "super-secret")
        with pytest.raises(AuthError) as e:
            await tp.token()
        assert "super-secret" not in str(e.value)


# ---------------------------------------------------------------- budget
def test_credit_cost() -> None:
    assert credit_cost(Settings().bbox.area_deg2) == 1
    assert credit_cost(500) == 4


def test_budget_respects_daily_quota_over_24h() -> None:
    b = CreditBudget(daily_credits=4000, min_interval_s=10.0)
    t = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    end = t + timedelta(days=1)
    calls = 0
    while t < end:
        b.record_call(t)
        calls += 1
        t += timedelta(seconds=b.next_interval(t))
    assert calls <= 4000
    assert calls > 3500  # and uses most of it


def test_budget_peak_is_faster_than_night() -> None:
    b = CreditBudget()
    night = b.next_interval(datetime(2026, 12, 10, 1, 0, tzinfo=UTC))  # 02:00 Zurich
    peak = b.next_interval(datetime(2026, 12, 10, 9, 0, tzinfo=UTC))  # 10:00 Zurich
    assert peak < night
    assert peak >= 10.0


def test_budget_exhausted_waits_for_next_day() -> None:
    b = CreditBudget(daily_credits=1)
    now = datetime(2026, 12, 10, 23, 0, tzinfo=UTC)
    b.record_call(now)
    assert b.next_interval(now) == pytest.approx(3600)


# ---------------------------------------------------------------- live source
def _settings() -> Settings:
    return Settings(opensky_client_id="id", opensky_client_secret="s", opensky_token_url=TOKEN)


async def _no_sleep(_: float) -> None:
    return None


@respx.mock
async def test_source_fetches_with_bearer_token() -> None:
    respx.post(TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 1800})
    )
    route = respx.get(f"{API}/states/all").mock(
        return_value=httpx.Response(200, json=SAMPLE, headers={"X-Rate-Limit-Remaining": "3999"})
    )
    src = OpenSkySource(_settings(), sleep=_no_sleep)
    batch = await src.next_batch()
    assert len(batch.states) == 2
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer tok"
    assert req.url.params["lamin"] == "45.8"
    assert src.budget.server_remaining == 3999
    await src.close()


@respx.mock
async def test_source_handles_429_and_5xx() -> None:
    respx.post(TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 1800})
    )
    respx.get(f"{API}/states/all").mock(
        side_effect=[
            httpx.Response(429, headers={"X-Rate-Limit-Retry-After-Seconds": "120"}),
            httpx.Response(503),
            httpx.ConnectTimeout("boom"),
            httpx.Response(200, json=SAMPLE),
        ]
    )
    src = OpenSkySource(_settings(), sleep=_no_sleep)
    results = [len((await src.next_batch()).states) for _ in range(4)]
    assert results == [0, 0, 0, 2]
    assert src.errors == 3
    await src.close()


def test_anonymous_quota() -> None:
    src = OpenSkySource(Settings(opensky_client_id=None, opensky_client_secret=None))
    assert src.budget.daily_credits == 400


# ---------------------------------------------------------------- cleaning
def test_cleaner_filters() -> None:
    c = Cleaner()
    now = 100.0
    states = [
        sv("ok"),
        sv("ground", ground=True),
        sv("stale", t=10.0),
        sv("noalt", alt=None),
        sv("high", alt=30_000.0),
        sv("zero", lat=0.0, lon=0.0),
    ]
    kept = c.filter(states, now)
    assert [s.icao24 for s in kept] == ["ok"]
    assert c.rejections == {
        "on_ground": 1,
        "stale": 1,
        "no_altitude": 1,
        "bad_altitude": 1,
        "no_position": 1,
    }


def test_cleaner_rejects_position_jump() -> None:
    c = Cleaner()
    c.filter([sv("a", t=100.0, lat=46.0)], 100.0)
    kept = c.filter([sv("a", t=110.0, lat=47.0)], 110.0)  # 60 NM in 10 s
    assert kept == []
    assert c.rejections["position_jump"] == 1


# ---------------------------------------------------------------- storage + replay
def _batches(n: int = 5) -> list[Batch]:
    return [
        Batch(t=1000.0 + 10 * i, states=[sv("a", t=1000.0 + 10 * i), sv("b", t=999.0 + 10 * i)])
        for i in range(n)
    ]


def test_recorder_roundtrip(tmp_path: Path) -> None:
    rec = ParquetRecorder(tmp_path)
    for b in _batches():
        rec.add(b)
    path = rec.flush()
    assert path is not None and "date=1970-01-01/hour=00" in str(path)
    back = frame_to_batches(read_dir(tmp_path))
    assert [b.t for b in back] == [b.t for b in _batches()]
    assert back[0].states == _batches()[0].states


async def test_replay_is_deterministic_and_controllable() -> None:
    src = ReplaySource(_batches(5), speed=0)
    seen = [(await src.next_batch()).t for _ in range(5)]
    assert seen == [1000.0, 1010.0, 1020.0, 1030.0, 1040.0]
    with pytest.raises(StopAsyncIteration):
        await src.next_batch()
    src.seek(1025.0)
    assert (await src.next_batch()).t == 1030.0


async def test_replay_loop() -> None:
    src = ReplaySource(_batches(2), speed=0, loop=True)
    assert [(await src.next_batch()).t for _ in range(3)] == [1000.0, 1010.0, 1000.0]


async def test_replay_speed_sleeps_scaled_gap() -> None:
    import time

    src = ReplaySource(_batches(2), speed=100.0)  # 10 s gap -> 0.1 s
    await src.next_batch()
    t0 = time.perf_counter()
    await src.next_batch()
    assert 0.08 < time.perf_counter() - t0 < 0.3


async def test_controls_interrupt_pending_frame_and_seek_while_paused() -> None:
    src = ReplaySource(_batches(5), speed=1)
    assert (await src.next_batch()).t == src.current_t == 1000
    pending = asyncio.create_task(src.next_batch())
    await asyncio.sleep(0)
    src.pause()
    src.seek(1030)
    assert (await asyncio.wait_for(pending, 1)).t == src.current_t == 1030
    assert src.paused
    assert [b.t for b in src.seek_history or []] == [1000, 1010, 1020]
    pending = asyncio.create_task(src.next_batch())
    await asyncio.sleep(0)
    assert not pending.done()
    src.play()
    src.set_speed(0)
    assert (await asyncio.wait_for(pending, 1)).t == 1040
    assert src.seek_history is None


async def test_pause_prevents_delivery_after_delay() -> None:
    src = ReplaySource(_batches(3), speed=500)
    await src.next_batch()
    pending = asyncio.create_task(src.next_batch())
    await asyncio.sleep(0)
    src.pause()
    await asyncio.sleep(0.05)
    assert not pending.done()
    src.play()
    assert (await asyncio.wait_for(pending, 1)).t == 1010
