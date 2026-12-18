"""Watch the recorder from a separate process, including during crash loops."""

import logging
import os
import time
from contextlib import suppress
from pathlib import Path

import httpx

from sepwatch.logging_setup import setup_logging

log = logging.getLogger(__name__)


def check(directory: Path, client: httpx.Client, url: str) -> None:
    heartbeat = directory / "last-batch"
    notified = directory / "notified"
    # Start the first grace period even if the recorder never starts.
    with suppress(FileExistsError):
        heartbeat.touch(exist_ok=False)
    last = heartbeat.stat().st_mtime_ns
    if time.time_ns() - last < 3600 * 10**9:
        return
    # Remember the exact batch even if traffic resumes during the HTTP request.
    if notified.exists() and notified.read_text() == str(last):
        return
    try:
        client.post(
            url, content="SepWatch: no OpenSky data received for at least 1 hour."
        ).raise_for_status()
    except httpx.HTTPError:
        # The exception can include a private topic URL.
        log.warning("ntfy delivery failed, retrying next minute")
        return
    notified.write_text(str(last))
    log.warning("recorder inactivity alert sent")


def main() -> None:
    setup_logging()
    url = os.environ["SEPWATCH_NTFY_URL"]
    if not url.startswith("https://"):
        raise SystemExit("SEPWATCH_NTFY_URL must use HTTPS")
    token = os.environ.get("SEPWATCH_NTFY_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(headers=headers, timeout=10) as client:
        while True:
            check(Path("/status"), client, url)
            time.sleep(60)


if __name__ == "__main__":
    main()
