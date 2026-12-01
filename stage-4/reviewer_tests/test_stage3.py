"""Reviewer tests for the Stage 3 changes: traffic, shifts, scheduled orders, late reports,
delivery estimates (eta)."""
from __future__ import annotations

import pytest

from conftest import OPS, err, town

TRAFFIC = [{"from": 0, "seconds_per_block": 20}, {"from": 700, "seconds_per_block": 32},
           {"from": 5000, "seconds_per_block": 20}]


def _town(**kw):
    body = town(kw.pop("couriers", 2), kw.pop("customers", 2), capacity=kw.pop("capacity", None))
    body.update(kw)
    return body


# ------------------------------------------------------------------ traffic

@pytest.mark.parametrize("traffic", [
    [], [{"from": 5, "seconds_per_block": 20}],
    [{"from": 0, "seconds_per_block": 20}, {"from": 0, "seconds_per_block": 30}],
    [{"from": 0, "seconds_per_block": 20}, {"from": 100, "seconds_per_block": 30},
     {"from": 50, "seconds_per_block": 20}],
    [{"from": 0, "seconds_per_block": 4}], [{"from": 0, "seconds_per_block": 121}],
    [{"from": 0, "seconds_per_block": 20.5}], [{"from": 0, "seconds_per_block": 20, "x": 1}],
    [{"from": 0}], "fast", None,
])
def test_bad_traffic_is_422(api, traffic):
    err(api.reset(_town(traffic=traffic)), 422, "validation_failed")


def test_traffic_bounds_accepted(api):
    ok = [{"from": 0, "seconds_per_block": 5}, {"from": 1, "seconds_per_block": 120}]
    assert api.reset(_town(traffic=ok)).status_code == 204


def test_promise_uses_rate_at_ready(api):
    assert api.reset(_town(traffic=TRAFFIC)).status_code == 204
    r = api.order(100, x=110, y=100)          # r1 at (100,100), prep 600 -> ready 700, rate 32
    if r.status_code == 409:
        pytest.skip("refused")
    o = r.json()["order"]
    assert o["ready_at"] == 700 and o["promised_by"] == 700 + 32 * 10 + 900
    assert o["scheduled_for"] is None


# ------------------------------------------------------------------ scheduled orders

def test_scheduled_for_validation_and_ready(api):
    assert api.reset(_town()).status_code == 204
    body = {"restaurant_id": "r1", "dropoff": {"x": 110, "y": 100}, "price": 5000, "at": 100}
    err(api.post("/orders", "utok1", {**body, "scheduled_for": 699}), 422, "validation_failed")
    err(api.post("/orders", "utok1", {**body, "scheduled_for": "900"}), 422, "validation_failed")
    err(api.post("/orders", "utok1", {**body, "scheduled_for": 900.5}), 422, "validation_failed")
    r = api.post("/orders", "utok1", {**body, "scheduled_for": 700})
    assert r.status_code in (201, 409)
    r = api.post("/orders", "utok1", {**body, "scheduled_for": 4000})
    if r.status_code == 201:
        o = r.json()["order"]
        assert o["scheduled_for"] == 4000 and o["ready_at"] == 4000
        assert o["promised_by"] == 4000 + 20 * 10 + 900
        # not dispatched earlier than 1800 s before ready_at is the starting policy only;
        # the contract requires nothing about when -- but a dispatch must stay valid.


# ------------------------------------------------------------------ shifts

@pytest.mark.parametrize("shift", [{"start": 10, "end": 10}, {"start": -1, "end": 10},
                                   {"start": 20, "end": 10}, {"start": 0}, {"start": 0, "end": 5, "x": 1},
                                   {"start": "0", "end": 10}, [0, 10]])
def test_bad_shift_is_422(api, shift):
    body = _town()
    body["couriers"][0]["shift"] = shift
    err(api.reset(body), 422, "validation_failed")


def test_shift_in_record_and_dispatch_only_on_shift(api):
    body = _town(couriers=1, customers=1)
    body["couriers"][0]["shift"] = {"start": 1000, "end": 9000}
    assert api.reset(body).status_code == 204
    c = api.get("/couriers/c1", OPS).json()
    assert c["shift"] == {"start": 1000, "end": 9000}
    r = api.order(100, x=110)
    if r.status_code == 409:
        pytest.skip("refused")
    assert r.json()["dispatches"] == []          # off shift at 100
    for at in range(160, 1000, 60):
        assert api.tick(at).json()["dispatches"] == [], at
    # on shift from 1000: invariant 4 now binds once promised_by passes
    o = r.json()["order"]
    now, got = 1000, []
    while not got and now <= o["promised_by"] + 60:
        got = api.tick(now).json()["dispatches"]
        now += 60
    assert got and got[0]["courier_id"] == "c1"
    d_at = api.get(f"/orders/{o['order_id']}", OPS).json()["dispatched_at"]
    assert 1000 <= d_at < 9000


def test_no_dispatch_after_shift_end_and_keeps_held(api):
    body = _town(couriers=1, customers=1, capacity=2)
    body["couriers"][0]["shift"] = {"start": 0, "end": 200}
    assert api.reset(body).status_code == 204
    r = api.order(100, x=110)
    if r.status_code == 409:
        pytest.skip("refused")
    for at in (160, 199, 200, 260):
        ds = api.tick(at).json()["dispatches"]
        if at >= 200:
            assert ds == []
    r2 = api.order(300, x=112)
    if r2.status_code == 201:
        assert r2.json()["dispatches"] == []     # off shift


# ------------------------------------------------------------------ late reports and eta

def _dispatched(api, at=100):
    r = api.order(at, x=110)
    if r.status_code == 409:
        pytest.skip("refused")
    o = r.json()["order"]
    now = at
    while api.get(f"/orders/{o['order_id']}", OPS).json()["courier_id"] is None:
        now += 60
        api.tick(now)
    o = api.get(f"/orders/{o['order_id']}", OPS).json()
    return o, o["courier_id"], now


def test_eta_fields(api):
    assert api.reset(_town(couriers=1, customers=1)).status_code == 204
    o, cid, now = _dispatched(api)
    assert isinstance(o["eta"], int) and o["eta"] >= now
    past = api.get(f"/orders/{o['order_id']}", OPS, as_of=now).json()
    assert past["eta"] is None
    # eta of a dispatched order: leave at dispatched_at from courier location, wait for ready
    c = api.get(f"/couriers/{cid}", OPS).json()
    loc, r1 = c["location"], {"x": 100, "y": 100}
    arrive = o["dispatched_at"] + 20 * (abs(loc["x"] - 100) + abs(loc["y"] - 100))
    pickup = max(arrive, o["ready_at"], now)
    drop = max(pickup + 20 * 10, now)
    assert o["eta"] == drop, (o, c)
    assert api.post("/couriers/c1/reports", "ctok1",
                    {"event": "picked_up", "order_id": o["order_id"], "at": pickup}).status_code == 200
    o2 = api.get(f"/orders/{o['order_id']}", OPS).json()
    assert o2["eta"] == pickup + 200
    assert api.post("/couriers/c1/reports", "ctok1",
                    {"event": "delivered", "order_id": o["order_id"], "at": pickup + 200}).status_code == 200
    assert api.get(f"/orders/{o['order_id']}", OPS).json()["eta"] is None


def test_late_report_rules(api):
    assert api.reset(_town(couriers=1, customers=1)).status_code == 204
    o, cid, now = _dispatched(api)
    oid = o["order_id"]
    pu = max(o["ready_at"], now)
    # the clock moves well past the stop
    hi = pu + 900
    assert api.tick(hi).status_code == 200
    # picked_up before dispatched_at is stale
    if o["dispatched_at"] > 0:
        err(api.report("c1", "picked_up", oid, o["dispatched_at"] - 1), 409, "stale_time")
    # late picked_up at its own at
    r = api.report("c1", "picked_up", oid, pu)
    assert r.status_code == 200, r.text
    rec = api.get(f"/orders/{oid}", OPS).json()
    assert rec["picked_up_at"] == pu and rec["status"] == "picked_up"
    assert api.get("/summary", OPS).json()["at"] == hi           # not lowered
    assert r.json()["courier"]["location"] == {"x": 100, "y": 100}
    # earlier than the courier's previous accepted report: stale
    err(api.report("c1", "delivered", oid, pu - 1), 409, "stale_time")
    # late delivered at its own at
    r = api.report("c1", "delivered", oid, pu + 200)
    assert r.status_code == 200
    rec = api.get(f"/orders/{oid}", OPS).json()
    assert rec["delivered_at"] == pu + 200
    s = api.get("/summary", OPS).json()
    assert s["at"] == hi and s["delivered"] == 1
    assert s["value"] == (o["price"] if pu + 200 <= o["promised_by"] else s["value"])


def test_late_delivery_recovers_value_after_cutoff(api):
    assert api.reset(_town(couriers=1, customers=1)).status_code == 204
    o, cid, now = _dispatched(api)
    oid = o["order_id"]
    pu = max(o["ready_at"], now)
    cut = o["promised_by"] + 1800
    assert api.tick(cut + 60).status_code == 200
    assert api.get("/summary", OPS).json()["value"] == -(o["price"] // 2)
    assert api.report("c1", "picked_up", oid, pu).status_code == 200
    assert api.report("c1", "delivered", oid, pu + 200).status_code == 200
    s = api.get("/summary", OPS).json()
    want = o["price"] if pu + 200 <= o["promised_by"] else \
        o["price"] * (1800 - (pu + 200 - o["promised_by"])) // 1800
    assert s["value"] == want, (s, o, pu)
    led = api.get("/ledger", OPS).json()["entries"]
    assert len(led) == 1 and led[0]["order_id"] == oid
