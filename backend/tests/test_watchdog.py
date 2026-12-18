import os
from pathlib import Path

import httpx
import pytest

from sepwatch.storage.watchdog import check

URL = "https://example.org/private-topic"


def test_outage_restart_and_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    def publish(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(publish)) as client:
        check(tmp_path, client, URL)
        heartbeat = tmp_path / "last-batch"
        start = heartbeat.stat().st_mtime_ns

        def tick(seconds: int) -> None:
            monkeypatch.setattr("time.time_ns", lambda: start + seconds * 10**9)
            check(tmp_path, client, URL)

        tick(3599)
        assert not requests
        tick(3600)
        tick(3660)
        assert len(requests) == 1
        assert requests[0].method == "POST"
        assert requests[0].url == URL
        resumed = start + 3700 * 10**9
        os.utime(heartbeat, ns=(resumed, resumed))
        tick(7299)
        assert len(requests) == 1
        tick(7300)
        assert len(requests) == 2


def test_retry_without_logging_topic(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    heartbeat = tmp_path / "last-batch"
    heartbeat.touch()
    os.utime(heartbeat, (1, 1))
    responses = iter([503, 200])
    transport = httpx.MockTransport(lambda _: httpx.Response(next(responses)))
    with httpx.Client(transport=transport) as client:
        check(tmp_path, client, URL)
        assert not (tmp_path / "notified").exists()
        assert "private-topic" not in caplog.text
        check(tmp_path, client, URL)
        assert (tmp_path / "notified").exists()
