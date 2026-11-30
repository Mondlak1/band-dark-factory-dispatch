"""Concurrency with one courier: 50 simultaneous requests may not break capacity, routes or
the at-most-once rules (§1 invariants under concurrency, stage-2 capacity)."""
from __future__ import annotations

import concurrent.futures as cf

from conftest import OPS, Api, town


def _par(n, fn):
    with cf.ThreadPoolExecutor(n) as ex:
        return list(ex.map(fn, range(n)))


def test_fifty_concurrent_orders_one_courier(api):
    assert api.reset(town(1, 5, capacity=2)).status_code == 204

    def go(i):
        a = Api()
        try:
            r = a.order(100, x=100 + i % 40, y=110, price=5000 + i, token=f"utok{1 + i % 5}")
            return r.status_code, r.json()
        finally:
            a.c.close()
    res = _par(50, go)
    assert all(s in (201, 409) for s, _ in res), [r for r in res if r[0] not in (201, 409)][:2]
    ids = [b["order"]["order_id"] for s, b in res if s == 201]
    assert len(ids) == len(set(ids))
    disp = [d for s, b in res if s == 201 for d in b["dispatches"]]
    assert len({d["order_id"] for d in disp}) == len(disp)
    c = api.get("/couriers/c1", OPS).json()
    assert len(c["order_ids"]) <= 2 and len(disp) <= 2
    assert {s["order_id"] for s in c["route"]} == set(c["order_ids"])
    rows = api.get("/orders", OPS, limit=200).json()["orders"]
    assert len(rows) == len(ids)
    assert sum(1 for o in rows if o["courier_id"]) == len(c["order_ids"])


def test_fifty_concurrent_reports_one_stop(api):
    assert api.reset(town(1, 1, capacity=1)).status_code == 204
    r = api.order(100, x=105)
    if r.status_code != 201:
        return
    now = 100
    while not api.get("/couriers/c1", OPS).json()["route"]:
        now += 60
        api.tick(now)
    c = api.get("/couriers/c1", OPS).json()
    oid = c["route"][0]["order_id"]
    ready = api.get(f"/orders/{oid}", OPS).json()["ready_at"]
    at = max(now, ready)

    def go(i):
        a = Api()
        try:
            r = a.report("c1", "picked_up", oid, at)
            return r.status_code, r.json()
        finally:
            a.c.close()
    res = _par(50, go)
    ok = [b for s, b in res if s == 200]
    assert len(ok) == 1, [s for s, _ in res]
    assert all(b["error"]["code"] == "wrong_state" for s, b in res if s != 200)
    c = api.get("/couriers/c1", OPS).json()
    assert c["status"] == "to_dropoff" and [s["action"] for s in c["route"]] == ["dropoff"]
    assert api.get(f"/orders/{oid}", OPS).json()["picked_up_at"] == at
