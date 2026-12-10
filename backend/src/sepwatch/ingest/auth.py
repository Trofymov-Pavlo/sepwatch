"""OAuth2 client-credentials token provider for the OpenSky API (SW-010)."""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

log = logging.getLogger(__name__)


class AuthError(RuntimeError):
    pass


class TokenProvider:
    """Fetches, caches and refreshes an access token. Safe for concurrent callers."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        token_url: str,
        client_id: str,
        client_secret: str,
        refresh_margin_s: float = 60.0,
    ) -> None:
        self._client = client
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._margin = refresh_margin_s
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    def _valid(self) -> bool:
        return self._token is not None and time.monotonic() < self._expires_at - self._margin

    async def token(self) -> str:
        if self._valid():
            assert self._token is not None
            return self._token
        async with self._lock:
            if self._valid():  # another task refreshed it while we waited
                assert self._token is not None
                return self._token
            await self._refresh()
            assert self._token is not None
            return self._token

    def invalidate(self) -> None:
        self._token = None

    async def _refresh(self) -> None:
        resp = await self._client.post(
            self._token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
        )
        if resp.status_code != 200:
            # Never log the secret, only the status.
            raise AuthError(f"OpenSky token request failed with HTTP {resp.status_code}")
        payload = resp.json()
        self._token = str(payload["access_token"])
        self._expires_at = time.monotonic() + float(payload.get("expires_in", 1800))
        log.info("opensky token refreshed, expires in %ss", payload.get("expires_in"))
