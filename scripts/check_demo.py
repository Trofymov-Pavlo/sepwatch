"""Exercise Caddy, the Python service and the bundled models after compose up."""

import json
from urllib.request import urlopen

from websockets.sync.client import connect


def check() -> None:
    with urlopen("http://web/", timeout=5) as response:
        assert b"<title>SepWatch</title>" in response.read()

    def get(path: str) -> dict:
        with urlopen(f"http://web/{path}", timeout=5) as response:
            return json.load(response)

    assert get("health")["mode"] == "replay"
    assert get("api/predictor")["active"] == "gbm"
    assert get("api/reference")["features"]
    replay = get("api/replay")
    assert replay["end"] - replay["start"] >= 7190
    with connect("ws://web/ws/traffic", open_timeout=5) as socket:
        first = json.loads(socket.recv(timeout=10))
        for _ in range(10):
            frame = json.loads(socket.recv(timeout=10))
            if frame["tracks"] and frame["t"] != first["t"]:
                assert frame["predictor"] == "gbm"
                assert any(track["unc"] for track in frame["tracks"])
                print("Replay OK · LightGBM + quantiles · tracks", len(frame["tracks"]))
                return
    raise AssertionError("Replay did not advance with active tracks")


if __name__ == "__main__":
    check()
