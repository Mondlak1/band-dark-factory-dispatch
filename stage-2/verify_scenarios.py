"""Play Stage 2 generated days directly against the decision service.

Usage: python verify_scenarios.py /path/to/kickoff [seed:orders:couriers ...]
Each scenario starts with a fresh SQLite database. Prints JSON lines for reproducibility.
"""

import json
import pathlib
import sys
import tempfile
import time
from urllib.parse import urlencode

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import world  # noqa: E402
from model import ApiError  # noqa: E402
from service import Service, error_response  # noqa: E402
from storage import Store  # noqa: E402


class Direct:
    def __init__(self, directory):
        self.service = Service(Store(directory))
        self.calls = 0
        self.slowest = 0.0

    def _call(self, method, path, token=None, body=None, key=None, params=None):
        began = time.perf_counter()
        try:
            result = self.service.handle(method, path, urlencode(params or {}),
                                         "Bearer " + token if token is not None else None,
                                         json.dumps(body).encode() if body is not None else b"",
                                         key)
        except ApiError as exc:
            result = error_response(exc)
        self.calls += 1
        self.slowest = max(self.slowest, time.perf_counter() - began)
        return result

    def reset(self, body):
        status, _ = self._call("POST", "/_test/reset", body=body)
        assert status == 204, status

    def get(self, path, token, **params):
        status, body = self._call("GET", path, token=token, params=params)
        assert status == 200, (status, body)
        return body

    def post(self, path, token, body, key):
        return self._call("POST", path, token=token, body=body, key=key)


if __name__ == "__main__":
    specs = sys.argv[2:] or ["2:24:3", "3:60:4", "5:120:8", "7:150:3", "11:300:4"]
    for spec in specs:
        seed, count, couriers = map(int, spec.split(":"))
        day = world.make_day(seed, orders=count, couriers=couriers,
                             restaurants=max(2, min(120, count // 3)), stage=2)
        with tempfile.TemporaryDirectory() as directory:
            direct = Direct(directory)
            began = time.perf_counter()
            played = world.World(day, direct, stage=2)
            steps = 0
            while played.step():
                steps += 1
                if steps % 101 == 0:
                    played.replay_last()
            world.audit(played)
            reopened = Direct(directory)
            played.service = reopened
            played.replay_last()
            world.audit(played)
            print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                              "value": played.result.value, "accepted": len(played.result.orders),
                              "refused": played.result.refused, "calls": direct.calls,
                              "slowest_seconds": round(direct.slowest, 4),
                              "elapsed_seconds": round(time.perf_counter()-began, 2)}), flush=True)
