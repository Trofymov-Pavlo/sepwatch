"""Live OpenSky source: /states/all over the Swiss bounding box (SW-011, SW-013)."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from sepwatch.config import Settings
from sepwatch.ingest.auth import TokenProvider
from sepwatch.ingest.budget import CreditBudget, credit_cost
from sepwatch.models import Batch, StateVector

log = logging.getLogger(__name__)


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def parse_states(payload: dict[str, Any]) -> Batch:
    """Map the OpenSky JSON response to a Batch. Field order is fixed by the OpenSky docs."""
    t = float(payload.get("time") or time.time())
    out: list[StateVector] = []
    for s in payload.get("states") or []:
        lon, lat = s[5], s[6]
        if lon is None or lat is None:
            continue
        time_position = s[3] if s[3] is not None else s[4]
        callsign = (s[1] or "").strip() or None
        out.append(
            StateVector(
                icao24=str(s[0]).lower(),
                callsign=callsign,
                t=float(time_position if time_position is not None else t),
                lat=float(lat),
                lon=float(lon),
                baro_alt_m=_f(s[7]),
                geo_alt_m=_f(s[13]) if len(s) > 13 else None,
                gs_ms=_f(s[9]),
                track_deg=_f(s[10]),
                vrate_ms=_f(s[11]),
                on_ground=bool(s[8]),
                squawk=s[14] if len(s) > 14 else None,
                last_contact=_f(s[4]),
            )
        )
    return Batch(t=t, states=out)


class OpenSkySource:
    mode = "live"

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        budget: CreditBudget | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self._client = client or httpx.AsyncClient(timeout=10.0)
        self._sleep = sleep
        self._clock = clock
        self.budget = budget or CreditBudget(
            daily_credits=settings.daily_credits,
            cost_per_call=credit_cost(settings.bbox.area_deg2),
            min_interval_s=settings.min_poll_interval_s,
            peak_hours_local=settings.peak_hours_local,
        )
        self._tokens: TokenProvider | None = None
        if settings.has_opensky_credentials:
            assert settings.opensky_client_id and settings.opensky_client_secret
            self._tokens = TokenProvider(
                self._client,
                settings.opensky_token_url,
                settings.opensky_client_id,
                settings.opensky_client_secret.get_secret_value(),
            )
        else:
            self.budget.daily_credits = min(self.budget.daily_credits, 400)  # anonymous quota
        self._next_call: float = 0.0
        self.errors = 0
        self._backoff = 1.0

    async def _request(self) -> httpx.Response:
        b = self.settings.bbox
        headers = {}
        if self._tokens is not None:
            headers["Authorization"] = f"Bearer {await self._tokens.token()}"
        return await self._client.get(
            f"{self.settings.opensky_api_url}/states/all",
            params={"lamin": b.lamin, "lomin": b.lomin, "lamax": b.lamax, "lomax": b.lomax},
            headers=headers,
        )

    async def fetch_once(self) -> Batch | None:
        """One API call with error handling. Returns None when no data could be fetched."""
        try:
            resp = await self._request()
        except (httpx.TimeoutException, httpx.TransportError) as e:
            self._fail(f"network error: {type(e).__name__}")
            return None
        now = self._clock()
        if resp.status_code == 200:
            self.budget.record_call(now)
            remaining = resp.headers.get("X-Rate-Limit-Remaining")
            if remaining is not None and remaining.isdigit():
                self.budget.server_remaining = int(remaining)
            self._backoff = 1.0
            return parse_states(resp.json())
        if resp.status_code == 429:
            retry = float(resp.headers.get("X-Rate-Limit-Retry-After-Seconds", "60"))
            log.warning("opensky rate limited, retry after %.0fs", retry)
            self.errors += 1
            self.budget.server_remaining = 0
            self._next_call = time.monotonic() + retry
            return None
        if resp.status_code == 401 and self._tokens is not None:
            self._tokens.invalidate()
        self._fail(f"HTTP {resp.status_code}")
        return None

    def _fail(self, reason: str) -> None:
        self.errors += 1
        delay = min(self._backoff, 60.0) * (1 + random.random() * 0.2)
        self._backoff = min(self._backoff * 2, 60.0)
        log.warning("opensky fetch failed (%s), backing off %.1fs", reason, delay)
        self._next_call = max(self._next_call, time.monotonic() + delay)

    async def next_batch(self) -> Batch:
        wait = self._next_call - time.monotonic()
        if wait > 0:
            await self._sleep(wait)
        start = time.monotonic()
        batch = await self.fetch_once()
        if batch is not None:
            interval = self.budget.next_interval(self._clock())
            self._next_call = max(self._next_call, start + interval)
            return batch
        return Batch(t=time.time(), states=[])

    async def close(self) -> None:
        await self._client.aclose()
