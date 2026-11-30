"""Final phase-2 probes (private). Usage: python probe_final.py <url> <mode>
modes: burst | plain31 | xfer21 | export"""
import concurrent.futures as cf
import json
import os
import sys
import time
import uuid

import httpx

sys.path.insert(0, os.path.join(os.environ.get("KICKOFF", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../kickoff")), "challenges/dispatch/test"))
import world as sim  # noqa: E402

url, mode = sys.argv[1], sys.argv[2]
svc = sim.Http(url)

if mode == "burst":
    day = sim.make_day(606, orders=5000, couriers=200)
    w = sim.World(day, svc, 1)
    peak = int(day["length"] * 0.68)
    while w.result.at < peak and w.step():
        pass
    custs = day["reset"]["customers"]
    places = day["reset"]["restaurants"]
    out = []
    for b in range(3):
        at = w.accepted_at

        def go(i):
            c = httpx.Client(base_url=url, timeout=1.0)
            r = places[(i * 7 + b) % len(places)]
            body = {"restaurant_id": r["restaurant_id"],
                    "dropoff": {"x": min(399, r["location"]["x"] + i % 20), "y": r["location"]["y"]},
                    "price": 8400, "at": at}
            t0 = time.monotonic()
            try:
                resp = c.post("/orders", json=body, headers={
                    "Authorization": f"Bearer {custs[i % len(custs)]['token']}",
                    "Idempotency-Key": uuid.uuid4().hex})
                return resp.status_code, time.monotonic() - t0
            except httpx.TimeoutException:
                return "TIMEOUT", time.monotonic() - t0
            finally:
                c.close()
        with cf.ThreadPoolExecutor(50) as ex:
            res = list(ex.map(go, range(50)))
        out.append({"burst": b + 1, "at": at, "max_s": round(max(t for _, t in res), 3),
                    "statuses": sorted({str(s) for s, _ in res}),
                    "timeouts": sum(1 for s, _ in res if s == "TIMEOUT")})
    print(json.dumps(out))
elif mode == "plain31":
    w = sim.World(sim.make_day(31, orders=800, couriers=30), svc, 1)
    w.play()
    sim.audit(w)
    print(json.dumps({"value": w.result.value, "refused": w.result.refused}))
elif mode == "xfer21":
    w, steps = sim.World(sim.make_day(21, orders=400, couriers=20), svc, 1), 0
    xfer = "--xfer" in sys.argv
    while w.step():
        steps += 1
        if xfer and steps in (300, 900):
            doc = svc.client.get("/_test/export", timeout=10).json()
            svc.reset(sim.make_day(99, orders=10, couriers=3)["reset"])
            assert svc.client.post("/_test/import", json=doc, timeout=10).status_code == 204
            w.replay_last()
    sim.audit(w)
    print(json.dumps({"xfer": xfer, "value": w.result.value, "refused": w.result.refused}))
elif mode == "export":
    day = sim.make_day(606, orders=5000, couriers=200)
    w = sim.World(day, svc, 1)
    w.play()
    ts = []
    for _ in range(5):
        t0 = time.monotonic()
        r = svc.client.get("/_test/export", timeout=10)
        ts.append(round(time.monotonic() - t0, 3))
    print(json.dumps({"export_s": ts, "bytes": len(r.content)}))
