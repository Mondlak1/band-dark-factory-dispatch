"""Stage 2 §Upgrades: play part of a day on the stage-1 service, export it, import into the
stage-2 service, check repeated responses come back exactly as the stage-1 service sent them,
then finish the day at stage 2 with audits.

  KICKOFF=... python upgrade_check.py <stage-1 url> <stage-2 url> [seed:orders:couriers] [stop]
"""
import json
import os
import sys

KICKOFF = os.environ.get("KICKOFF", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../kickoff"))
sys.path.insert(0, os.path.join(KICKOFF, "challenges/dispatch/test"))
import world as sim  # noqa: E402

prev_url, url = sys.argv[1], sys.argv[2]
seed, orders, couriers = (int(x) for x in (sys.argv[3] if len(sys.argv) > 3 else "41:600:20").split(":"))
stop = int(sys.argv[4]) if len(sys.argv) > 4 else 900
prev_stage = int(sys.argv[5]) if len(sys.argv) > 5 else 1
NEW_STAGE = 3
prev, cur = sim.Http(prev_url), sim.Http(url)
day = sim.make_day(seed, orders=orders, couriers=couriers, stage=prev_stage)
w = sim.World(day, prev, prev_stage)
history = []
for _ in range(stop):
    if not w.step():
        break
    history.append((w.last, w.last_answer))
doc = prev.client.get("/_test/export", timeout=10)
assert doc.status_code == 200, doc.text[:200]
r = cur.client.post("/_test/import", json=doc.json(), timeout=10)
assert r.status_code == 204, (r.status_code, r.text[:300])
w.service, w.stage = cur, NEW_STAGE
# every completed response is repeated exactly (sample of the history plus the last one)
mismatch = []
for (path, token, body, key), answer in history[::max(1, len(history) // 40)] + history[-1:]:
    again = cur.post(path, token, body, key)
    if again != answer:
        mismatch.append({"path": path, "body": body, "first": answer, "again": again})
sim.audit(w)
steps = 0
while w.step():
    steps += 1
    if steps % 500 == 0:
        sim.audit(w)
sim.audit(w)
print(json.dumps({"from_stage": prev_stage, "stop": stop, "replayed_ok": not mismatch, "mismatch": mismatch[:2],
                  "value": w.result.value, "refused": w.result.refused}))
