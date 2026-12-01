"""Reviewer Docker-level checks for a stage folder (run where `docker` works, e.g. WSL):

  python docker_checks.py <stage-dir> cold            five cold starts, each on a new container
  python docker_checks.py <stage-dir> restart         a day with SIGKILL restarts mid-day
  python docker_checks.py <stage-dir> score S:O:C ... play days (fresh container each), audit,
                                                      print value / slowest per day
  python docker_checks.py <stage-dir> latency         5,000 orders / 200 couriers, GET timings

Containers run with the official limits: --cpus 2 --memory 3g, PORT=8080.
Set KICKOFF to the kickoff checkout so the official simulator can be imported.
"""
from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import uuid

import httpx

KICKOFF = pathlib.Path(os.environ.get("KICKOFF", pathlib.Path(__file__).resolve().parents[3] / "kickoff"))
sys.path.insert(0, str(KICKOFF / "challenges/dispatch/test"))
import world as sim  # noqa: E402


def sh(*args, check=True):
    p = subprocess.run(args, capture_output=True, text=True)
    if check and p.returncode:
        raise RuntimeError(f"{args}: {p.stderr[-2000:]}")
    return p.stdout.strip()


def build(ctx):
    tag = f"rv-{uuid.uuid4().hex[:8]}"
    sh("docker", "build", "-q", "-t", tag, str(ctx))
    return tag


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run(image):
    port, name = free_port(), f"rv-svc-{uuid.uuid4().hex[:8]}"
    sh("docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
       "-e", "PORT=8080", "-p", f"127.0.0.1:{port}:8080", image)
    return name, f"http://127.0.0.1:{port}"


def wait_health(url, limit=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        try:
            r = httpx.get(f"{url}/health", timeout=2)
            if r.status_code == 200:
                return time.monotonic() - t0, r.text
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    raise RuntimeError("no /health within 60 s")


def timed(fn):
    t0 = time.monotonic()
    r = fn()
    return r, time.monotonic() - t0


def cold(image, n=5):
    out = []
    for i in range(n):
        name, url = run(image)
        try:
            ready, body = wait_health(url)
            c = httpx.Client(base_url=url, timeout=10)
            day = sim.make_day(500 + i, orders=50, couriers=5, stage=3)
            r, t_reset = timed(lambda: c.post("/_test/reset", json=day["reset"]))
            cust = day["reset"]["customers"][0]["token"]
            o = day["orders"][0]
            r2, t_order = timed(lambda: c.post("/orders", json={
                "restaurant_id": o["restaurant_id"], "dropoff": o["dropoff"],
                "price": o["price"], "at": 1}, headers={
                "Authorization": f"Bearer {cust}", "Idempotency-Key": "k1"}))
            r3, t_sum = timed(lambda: c.get("/summary", headers={
                "Authorization": f"Bearer {day['reset']['ops_token']}"}))
            out.append({"run": i + 1, "ready_s": round(ready, 2), "health_body": body[:80],
                        "reset": [r.status_code, round(t_reset, 3)],
                        "order": [r2.status_code, round(t_order, 3)],
                        "summary": [r3.status_code, round(t_sum, 3)]})
        finally:
            sh("docker", "rm", "-f", name, check=False)
    return out


def restart(image, seed=31, orders=800, couriers=30, kills=(150, 700, 1500)):
    name, url = run(image)
    try:
        wait_health(url)
        svc = sim.Http(url)
        day = sim.make_day(seed, orders=orders, couriers=couriers, stage=3)
        w, steps, log = sim.World(day, svc, 3), 0, []
        while w.step():
            steps += 1
            if steps in kills:
                sh("docker", "restart", "--signal", "KILL", name)
                ready, _ = wait_health(url)
                svc.reconnect()
                w.replay_last()       # the last answered request is remembered
                sim.audit(w)          # everything answered before the kill is still true
                log.append({"step": steps, "ready_s": round(ready, 2)})
        sim.audit(w)
        return {"steps": steps, "kills": log, "value": w.result.value,
                "slowest": round(svc.slowest, 3)}
    finally:
        sh("docker", "rm", "-f", name, check=False)


def score(image, specs):
    rows = []
    for spec in specs:
        seed, orders, couriers = (int(x) for x in spec.split(":"))
        name, url = run(image)
        try:
            wait_health(url)
            svc = sim.Http(url)
            day = sim.make_day(seed, orders=orders, couriers=couriers, stage=3)
            row = {"seed": seed, "orders": orders, "couriers": couriers,
                   "ceiling": sum(o["price"] for o in day["orders"])}
            t0 = time.monotonic()
            try:
                w = sim.World(day, svc, 3)
                w.play()
                sim.audit(w)
                row.update(value=w.result.value, refused=w.result.refused,
                           accepted=len(w.result.orders))
            except Exception as e:  # noqa: BLE001
                row.update(value=None, broke=f"{type(e).__name__}: {e}"[:400])
            row.update(slowest=round(svc.slowest, 3), calls=svc.calls,
                       wall_s=round(time.monotonic() - t0, 1))
            rows.append(row)
            print(json.dumps(row), flush=True)
        finally:
            sh("docker", "rm", "-f", name, check=False)
    return rows


def latency(image, seed=606, orders=5000, couriers=200):
    name, url = run(image)
    try:
        wait_health(url)
        svc = sim.Http(url)
        day = sim.make_day(seed, orders=orders, couriers=couriers, stage=3)
        w = sim.World(day, svc, 3)
        w.play()
        ops = {"Authorization": f"Bearer {day['reset']['ops_token']}"}
        c = httpx.Client(base_url=url, timeout=10)
        gets = {}
        for path in ("/summary", "/orders?limit=200", "/ledger?limit=200",
                     "/orders?limit=200&status=delivered", "/couriers/c000"):
            worst = 0
            for _ in range(5):
                _, t = timed(lambda: c.get(path, headers=ops))
                worst = max(worst, t)
            gets[path] = round(worst, 3)
        _, t_exp = timed(lambda: c.get("/_test/export"))
        t0 = time.monotonic()
        sim.audit(w)
        audit_s = round(time.monotonic() - t0, 1)
        # abrupt stop at full volume: time to ready, then everything still true
        sh("docker", "restart", "--signal", "KILL", name)
        ready, _ = wait_health(url)
        svc.reconnect()
        c = httpx.Client(base_url=url, timeout=10)
        _, first = timed(lambda: c.get("/summary", headers=ops))
        w.replay_last()
        sim.audit(w)
        return {"slowest_post": round(svc.slowest, 3), "calls": svc.calls, "gets": gets,
                "export_s": round(t_exp, 3), "audit_s": audit_s,
                "restart_ready_s": round(ready, 2), "first_get_after_restart_s": round(first, 3),
                "value": w.result.value}
    finally:
        sh("docker", "rm", "-f", name, check=False)


if __name__ == "__main__":
    ctx, what, *rest = sys.argv[1:]
    image = os.environ.get("IMAGE") or build(ctx)
    print("image", image, flush=True)
    if what == "cold":
        print(json.dumps(cold(image), indent=1))
    elif what == "restart":
        print(json.dumps(restart(image)))
    elif what == "score":
        score(image, rest)
    elif what == "latency":
        print(json.dumps(latency(image)))
