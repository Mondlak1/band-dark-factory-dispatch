"""In-process: play a small day on the candidate's service core with the exchange wall
cutoff forced to 0 (and to a tiny value), proving the safety cutoff returns a safe answer.
Usage: python cutoff_probe.py <stage-1 dir> <cutoff seconds>"""
import functools
import json
import os
import sys
import tempfile

stage, cutoff = sys.argv[1], float(sys.argv[2])
sys.path.insert(0, stage)
sys.path.insert(0, os.path.join(os.environ.get("KICKOFF", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../kickoff")), "challenges/dispatch/test"))
import policy  # noqa: E402
import service  # noqa: E402
import world as sim  # noqa: E402
from storage import Store  # noqa: E402

service.choose = functools.partial(policy.exchange_choose, wall_cutoff_seconds=cutoff)


class Adapter:
    def __init__(self):
        self.app = service.Service(Store(tempfile.mkdtemp()))
        self.calls, self.slowest = 0, 0.0

    def reset(self, body):
        st, _ = self.app.handle("POST", "/_test/reset", "", None, json.dumps(body).encode(), None)
        assert st == 204

    def post(self, path, token, body, key):
        self.calls += 1
        try:
            return self.app.handle("POST", path, "", f"Bearer {token}", json.dumps(body).encode(), key)
        except service.ApiError as e:
            return service.error_response(e)

    def get(self, path, token, **params):
        from urllib.parse import urlencode
        st, body = self.app.handle("GET", path, urlencode(params), f"Bearer {token}", b"", None)
        assert st == 200, body
        return body


a = Adapter()
w = sim.World(sim.make_day(42, orders=300, couriers=20), a, 1)
w.play()
sim.audit(w)
print(json.dumps({"cutoff": cutoff, "value": w.result.value, "refused": w.result.refused,
                  "accepted": len(w.result.orders)}))
