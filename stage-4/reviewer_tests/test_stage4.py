"""Reviewer tests for the Stage 4 changes: cancellations, couriers going offline, undoing a
report, two-restaurant orders."""
from __future__ import annotations


import pytest

from conftest import OPS, err, town


def _town(couriers=1, customers=2, capacity=None):
    return town(couriers, customers, capacity=capacity)


def cancel(api, oid, at, token="utok1", key="auto"):
    return api.post(f"/orders/{oid}/cancel", token, {"at": at}, key)


def _place(api, at=100, **kw):
    r = api.order(at, **kw)
    if r.status_code == 409:
        pytest.skip("refused")
    assert r.status_code == 201, r.text
    return r.json()


def _dispatch(api, oid, at):
    now = at
    while api.get(f"/orders/{oid}", OPS).json()["courier_id"] is None:
        now += 60
        api.tick(now)
    return api.get(f"/orders/{oid}", OPS).json(), now


# ------------------------------------------------------------------ cancellations

def test_cancel_placed_order(api):
    body = _town(couriers=1)
    body["couriers"][0]["shift"] = {"start": 1000, "end": 60000}   # nobody on shift until 1000
    assert api.reset(body).status_code == 204
    o = _place(api, 100)["order"]
    assert o["status"] == "placed" and o["cancelled_at"] is None
    err(cancel(api, o["order_id"], 150, token="utok2"), 404, "not_found")
    err(cancel(api, o["order_id"], 150, token="ctok1"), 403, "forbidden")
    err(api.post(f"/orders/{o['order_id']}/cancel", "utok1", {"at": 150}, key=None), 422,
        "validation_failed")
    err(api.post(f"/orders/{o['order_id']}/cancel", "utok1", {"at": 150, "x": 1}), 422,
        "validation_failed")
    err(cancel(api, "nope", 150), 404, "not_found")
    r = cancel(api, o["order_id"], 150, key="c1")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(("order", "dispatches", "routes")) <= set(b)
    assert b["order"]["status"] == "cancelled" and b["order"]["cancelled_at"] == 150
    again = cancel(api, o["order_id"], 150, key="c1")
    assert (again.status_code, again.json()) == (200, b)
    err(cancel(api, o["order_id"], 160), 409, "too_late")
    rows = api.get("/orders", OPS, status="cancelled").json()["orders"]
    assert [x["order_id"] for x in rows] == [o["order_id"]]
    s = api.get("/summary", OPS).json()
    assert s["cancelled"] == 1 and s["accepted"] == 1 and s["value"] == 0
    # never dispatched, even past its promise with couriers on shift
    for at in range(1000, 1000 + 1200, 60):
        assert all(d["order_id"] != o["order_id"] for d in api.tick(at).json()["dispatches"])
    assert api.get(f"/orders/{o['order_id']}", OPS).json()["courier_id"] is None
    # as_of before the cancellation
    past = api.get(f"/orders/{o['order_id']}", OPS, as_of=149).json()
    assert past["status"] == "placed" and past["cancelled_at"] is None
    assert api.get("/summary", OPS, as_of=149).json()["cancelled"] == 0


def test_cancel_lost_order_values_zero(api):
    body = _town(couriers=1)
    body["couriers"][0]["shift"] = {"start": 90000, "end": 90001}
    assert api.reset(body).status_code == 204
    o = _place(api, 100, price=3333)["order"]
    api.tick(o["promised_by"] + 1900)
    assert api.get("/summary", OPS).json()["value"] == -(3333 // 2)
    assert cancel(api, o["order_id"], o["promised_by"] + 1960).status_code == 200
    assert api.get("/summary", OPS).json()["value"] == 0


def test_cancel_dispatched_is_too_late(api):
    assert api.reset(_town()).status_code == 204
    o = _place(api, 100)["order"]
    o, now = _dispatch(api, o["order_id"], 100)
    err(cancel(api, o["order_id"], now), 409, "too_late")
    assert api.get(f"/orders/{o['order_id']}", OPS).json()["status"] == "dispatched"


# ------------------------------------------------------------------ offline

def _offline(api, cid, at, key="auto", body=None):
    return api.post(f"/couriers/{cid}/reports", f"ctok{cid[1:]}", body or {"event": "offline", "at": at}, key)


def test_offline_rules(api):
    assert api.reset(_town(couriers=2, capacity=2)).status_code == 204
    err(_offline(api, "c1", 50, body={"event": "offline", "order_id": "x", "at": 50}), 422,
        "validation_failed")
    api.tick(200)
    err(_offline(api, "c1", 100), 409, "stale_time")
    r = _offline(api, "c1", 200)
    assert r.status_code == 200, r.text
    assert set(("courier", "dispatches", "routes")) <= set(r.json())
    assert r.json()["courier"]["offline"] is True
    assert api.get("/couriers/c1", OPS).json()["offline"] is True
    err(_offline(api, "c1", 260), 409, "wrong_state")
    # no dispatch to an offline courier afterwards
    for i in range(3):
        r = api.order(300 + i, x=105 + i)
        if r.status_code == 201:
            assert all(d["courier_id"] != "c1" for d in r.json()["dispatches"])
    for at in range(360, 2400, 60):
        assert all(d["courier_id"] != "c1" for d in api.tick(at).json()["dispatches"])


def test_offline_releases_unpicked_orders(api):
    """The app sends offline only when idle or right after a reported stop (stage 4). Hold two
    orders, report the first stop, then go offline: an order with nothing picked up goes back
    to placed; one with a pickup made stays."""
    assert api.reset(_town(couriers=1, capacity=2)).status_code == 204
    a = _place(api, 100, x=105)["order"]
    b = _place(api, 101, x=108)["order"]
    now = 101
    for _ in range(40):
        c = api.get("/couriers/c1", OPS).json()
        if len(c["order_ids"]) == 2:
            break
        now += 60
        api.tick(now)
    if len(c["order_ids"]) != 2:
        pytest.skip("policy did not batch both orders on the one courier")
    first = c["route"][0]
    assert first["action"] == "pickup"
    fo = api.get(f"/orders/{first['order_id']}", OPS).json()
    pu = max(now, fo["ready_at"])
    assert api.report("c1", "picked_up", first["order_id"], pu).status_code == 200
    r = _offline(api, "c1", pu)
    assert r.status_code == 200, r.text
    other = b["order_id"] if first["order_id"] == a["order_id"] else a["order_id"]
    rec = api.get(f"/orders/{other}", OPS).json()
    if rec["picked_up_at"] is None:
        assert rec["status"] == "placed" and rec["courier_id"] is None and rec["dispatched_at"] is None
    c = api.get("/couriers/c1", OPS).json()
    assert first["order_id"] in c["order_ids"] and other not in c["order_ids"]
    assert [s["order_id"] for s in c["route"]] == [first["order_id"]]


def test_offline_when_idle(api):
    assert api.reset(_town(couriers=2)).status_code == 204
    r = _offline(api, "c2", 10)
    assert r.status_code == 200 and r.json()["courier"]["offline"] is True
    assert r.json()["courier"]["status"] == "idle"


def test_offline_keeps_picked_orders(api):
    assert api.reset(_town(couriers=1, capacity=2)).status_code == 204
    o = _place(api, 100)["order"]
    o, now = _dispatch(api, o["order_id"], 100)
    pu = max(now, o["ready_at"])
    assert api.report("c1", "picked_up", o["order_id"], pu).status_code == 200
    assert _offline(api, "c1", pu).status_code == 200
    c = api.get("/couriers/c1", OPS).json()
    assert c["order_ids"] == [o["order_id"]] and c["route"][0]["action"] == "dropoff"
    assert api.report("c1", "delivered", o["order_id"], pu + 200).status_code == 200


# ------------------------------------------------------------------ undo

def _undo(api, cid, oid, at, key="auto"):
    return api.post(f"/couriers/{cid}/reports", f"ctok{cid[1:]}",
                    {"event": "undo", "order_id": oid, "at": at}, key)


def test_undo_rules_and_effects(api):
    assert api.reset(_town(couriers=1, capacity=2)).status_code == 204
    err(_undo(api, "c1", "x", 10), 409, "wrong_state")              # no report yet
    o = _place(api, 100)["order"]
    oid = o["order_id"]
    o, now = _dispatch(api, oid, 100)
    loc0 = api.get("/couriers/c1", OPS).json()["location"]
    pu = max(now, o["ready_at"])
    assert api.report("c1", "picked_up", oid, pu).status_code == 200
    err(_undo(api, "c1", "other", pu + 10), 409, "wrong_order")
    err(_undo(api, "c1", oid, pu - 1), 409, "stale_time")
    r = _undo(api, "c1", oid, pu + 10)
    assert r.status_code == 200, r.text
    rec = api.get(f"/orders/{oid}", OPS).json()
    assert rec["picked_up_at"] is None and rec["status"] == "dispatched"
    c = api.get("/couriers/c1", OPS).json()
    assert c["route"][0] == {"order_id": oid, "action": "pickup"} and c["location"] == loc0
    err(_undo(api, "c1", oid, pu + 20), 409, "wrong_state")         # last report was undo
    # as_of: the stop was never made
    assert api.get(f"/orders/{oid}", OPS, as_of=pu + 5).json()["picked_up_at"] is None
    # redo for real, deliver, then undo the delivery
    assert api.report("c1", "picked_up", oid, pu + 100).status_code == 200
    assert api.report("c1", "delivered", oid, pu + 300).status_code == 200
    assert len(api.get("/ledger", OPS).json()["entries"]) == 1
    assert api.get("/couriers/c1", OPS).json()["delivered_count"] == 1
    r = _undo(api, "c1", oid, pu + 310)
    assert r.status_code == 200, r.text
    assert api.get("/ledger", OPS).json()["entries"] == []
    c = api.get("/couriers/c1", OPS).json()
    assert c["delivered_count"] == 0 and c["order_ids"] == [oid]
    assert c["route"][0] == {"order_id": oid, "action": "dropoff"}
    assert c["location"] == {"x": 100, "y": 100}
    rec = api.get(f"/orders/{oid}", OPS).json()
    assert rec["delivered_at"] is None and rec["status"] == "picked_up"
    s = api.get("/summary", OPS).json()
    assert s["delivered"] == 0 and s["restaurant_total"] == 0


def test_undo_after_offline_is_wrong_state(api):
    assert api.reset(_town(couriers=1)).status_code == 204
    assert _offline(api, "c1", 50).status_code == 200
    err(_undo(api, "c1", "x", 60), 409, "wrong_state")


# ------------------------------------------------------------------ two restaurants

def _order2(api, at, second, token="utok1", **kw):
    body = {"restaurant_id": "r1", "dropoff": {"x": 120, "y": 110}, "price": 9000, "at": at,
            "second_restaurant_id": second, **kw}
    return api.post("/orders", token, body)


@pytest.mark.parametrize("second", ["r1", "nope", "", 5])
def test_second_restaurant_validation(api, second):
    assert api.reset(_town()).status_code == 204
    err(_order2(api, 100, second), 422, "validation_failed")


def test_two_restaurant_order_lifecycle(api):
    assert api.reset(_town(couriers=1, capacity=2)).status_code == 204
    r = _order2(api, 100, "r2")
    if r.status_code == 409:
        pytest.skip("refused")
    o = r.json()["order"]
    # r1 (100,100) prep 600 -> 700; r2 (130,100) prep 300 -> 400; ready=700
    assert o["second_restaurant_id"] == "r2" and o["second_ready_at"] == 400
    assert o["promised_by"] == 700 + 20 * 30 + 20 * (10 + 10) + 900
    assert o["second_picked_up_at"] is None
    oid = o["order_id"]
    o, now = _dispatch(api, oid, 100)
    c = api.get("/couriers/c1", OPS).json()
    acts = [s["action"] for s in c["route"]]
    assert sorted(acts) == ["dropoff", "pickup", "second_pickup"] and acts[-1] == "dropoff"
    assert c["status"] == "to_pickup"
    first = c["route"][0]["action"]
    ev = {"pickup": "picked_up", "second_pickup": "second_picked_up"}
    other = "second_pickup" if first == "pickup" else "pickup"
    t1 = max(now, 700 if first == "pickup" else 400)
    if first == "pickup":
        err(api.report("c1", "picked_up", oid, 699), 409, "not_ready")
    r = api.report("c1", ev[first], oid, t1)
    assert r.status_code == 200, r.text
    assert api.get(f"/orders/{oid}", OPS).json()["status"] == "dispatched"
    err(cancel(api, oid, t1), 409, "too_late")
    t2 = max(t1 + 1, 700 if other == "pickup" else 400)
    assert api.report("c1", ev[other], oid, t2).status_code == 200
    rec = api.get(f"/orders/{oid}", OPS).json()
    assert rec["status"] == "picked_up" and rec["second_picked_up_at"] is not None
    assert api.report("c1", "delivered", oid, t2 + 300).status_code == 200
    e = api.get("/ledger", OPS).json()["entries"][0]
    rs = 9000 * 70 // 100
    assert e["second_restaurant_id"] == "r2" and e["second_restaurant"] == rs // 2
    assert e["restaurant"] == rs - rs // 2
    assert e["restaurant"] + e["second_restaurant"] + e["courier"] + e["platform"] == 9000
    s = api.get("/summary", OPS).json()
    assert s["restaurant_total"] == rs


def test_one_restaurant_ledger_has_null_second(api):
    assert api.reset(_town()).status_code == 204
    o = _place(api, 100)["order"]
    assert o["second_restaurant_id"] is None and o["second_ready_at"] is None
    o, now = _dispatch(api, o["order_id"], 100)
    pu = max(now, o["ready_at"])
    api.report("c1", "picked_up", o["order_id"], pu)
    api.report("c1", "delivered", o["order_id"], pu + 100)
    e = api.get("/ledger", OPS).json()["entries"][0]
    assert e["second_restaurant_id"] is None and e["second_restaurant"] == 0
