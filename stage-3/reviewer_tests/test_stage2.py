"""Reviewer tests for the Stage 2 changes: capacity, routes, reports, the courier record,
GET /couriers, reading the past (as_of)."""
from __future__ import annotations

import pytest

from conftest import OPS, err, town


def _route_ok(c, orders):
    """The courier record is internally consistent (stage-2 §Routes, §The courier record)."""
    stops = [(s["order_id"], s["action"]) for s in c["route"]]
    for oid in c["order_ids"]:
        o = orders[oid]
        need = [(oid, "dropoff")] if o["picked_up_at"] is not None else [(oid, "pickup"), (oid, "dropoff")]
        assert sorted(s for s in stops if s[0] == oid) == sorted(need), (oid, stops)
        if (oid, "pickup") in stops:
            assert stops.index((oid, "pickup")) < stops.index((oid, "dropoff"))
    assert {s[0] for s in stops} == set(c["order_ids"])
    assert len(c["order_ids"]) <= c["capacity"]
    if not stops:
        assert c["status"] == "idle" and c["order_id"] is None
    else:
        assert c["status"] == ("to_pickup" if stops[0][1] == "pickup" else "to_dropoff")
        assert c["order_id"] == stops[0][0]


# ------------------------------------------------------------------ capacity / reset

@pytest.mark.parametrize("cap", [0, 5, -1, "2", True, 1.5, None])
def test_bad_capacity_is_422(api, cap):
    body = town()
    body["couriers"][0]["capacity"] = cap
    err(api.reset(body), 422, "validation_failed")


@pytest.mark.parametrize("cap", [1, 2, 3, 4])
def test_capacity_shown(api, cap):
    assert api.reset(town(capacity=cap)).status_code == 204
    c = api.get("/couriers/c1", OPS).json()
    assert c["capacity"] == cap and c["order_ids"] == [] and c["route"] == []


def test_capacity_defaults_to_1(t):
    assert t.get("/couriers/c2", OPS).json()["capacity"] == 1


# ------------------------------------------------------------------ GET /couriers

def test_list_couriers_in_id_order(api):
    body = town(3)
    for c, ident in zip(body["couriers"], ("c2", "c10", "c1")):
        c["courier_id"] = ident
    assert api.reset(body).status_code == 204
    got = api.get("/couriers", OPS).json()
    assert set(got) == {"couriers"} or "couriers" in got
    assert [c["courier_id"] for c in got["couriers"]] == ["c1", "c10", "c2"]
    for c in got["couriers"]:
        assert c == api.get(f"/couriers/{c['courier_id']}", OPS).json()


@pytest.mark.parametrize("token", ["utok1", "ctok1"])
def test_list_couriers_forbidden(t, token):
    err(t.get("/couriers", token), 403, "forbidden")
    err(t.get("/couriers"), 401, "unauthenticated")


# ------------------------------------------------------------------ routes in responses

def test_every_state_response_carries_routes(t):
    r = t.order(100)
    assert r.status_code in (201, 409)
    if r.status_code == 201:
        assert isinstance(r.json()["routes"], list)
    tick = t.tick(160)
    assert isinstance(tick.json()["routes"], list) and isinstance(tick.json()["dispatches"], list)


def _orders(t):
    return {o["order_id"]: o for o in t.get("/orders", OPS, limit=200).json()["orders"]}


def test_capacity_two_holds_two_and_route_is_valid(api):
    assert api.reset(town(1, 2, capacity=2)).status_code == 204
    placed = []
    for i, at in enumerate((100, 110, 120)):
        r = api.order(at, x=105 + i, token=f"utok{1 + i % 2}")
        if r.status_code == 201:
            placed.append(r.json()["order"]["order_id"])
            body = r.json()
            ds = body["dispatches"]
            assert len({d["order_id"] for d in ds}) == len(ds)
    c = api.get("/couriers/c1", OPS).json()
    assert len(c["order_ids"]) <= 2
    _route_ok(c, _orders(api))


def test_courier_record_matches_after_each_step(api):
    """Drive one capacity-2 courier through two orders by its own route; the record stays
    consistent and the reports follow the first stop."""
    assert api.reset(town(1, 1, capacity=2)).status_code == 204
    for at, x in ((100, 105), (101, 108)):
        api.order(at, x=x)
    now = 101
    for _ in range(400):
        c = api.get("/couriers/c1", OPS).json()
        orders = _orders(api)
        _route_ok(c, orders)
        if not c["route"]:
            if all(o["status"] == "delivered" for o in orders.values()):
                break
            now += 60
            api.tick(now)
            continue
        first = c["route"][0]
        o = orders[first["order_id"]]
        if first["action"] == "pickup":
            now = max(now + 1, o["ready_at"])
            r = api.report("c1", "picked_up", o["order_id"], now)
        else:
            now += 1
            r = api.report("c1", "delivered", o["order_id"], now)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(("courier", "dispatches", "routes")) <= set(body)
        assert body["courier"] == api.get("/couriers/c1", OPS).json()
    led = api.get("/ledger", OPS).json()["entries"]
    assert len(led) == len(_orders(api))
    for e in led:
        assert e["restaurant"] + e["courier"] + e["platform"] == e["price"]


# ------------------------------------------------------------------ reports

def test_report_refusals_stage2(api):
    assert api.reset(town(2, 1, capacity=2)).status_code == 204
    a = api.order(100, x=105).json()
    b = api.order(101, x=107)
    now = 101
    while api.get("/couriers/c1", OPS).json()["order_id"] is None and \
            api.get("/couriers/c2", OPS).json()["order_id"] is None:
        now += 60
        api.tick(now)
    cs = {cid: api.get(f"/couriers/{cid}", OPS).json() for cid in ("c1", "c2")}
    cid = next(k for k, v in cs.items() if v["route"])
    other = "c2" if cid == "c1" else "c1"
    c = cs[cid]
    first = c["route"][0]
    oid = first["order_id"]
    o = api.get(f"/orders/{oid}", OPS).json()
    # not held by this courier -> wrong_order (beats wrong_state and not_ready)
    if not cs[other]["order_ids"]:
        err(api.report(other, "delivered", oid, now), 409, "wrong_order")
    err(api.report(cid, "picked_up", "nope", now), 409, "wrong_order")
    # a held order's dropoff while the first stop is its pickup -> wrong_state
    err(api.report(cid, "delivered", oid, max(now, o["ready_at"])), 409, "wrong_state")
    # a held order that is not first: wrong_state, even before ready_at
    later = [s for s in c["route"][1:] if s["action"] == "pickup" and s["order_id"] != oid]
    if later:
        err(api.report(cid, "picked_up", later[0]["order_id"], now), 409, "wrong_state")
    # first stop but before ready -> not_ready
    if o["ready_at"] > now:
        err(api.report(cid, "picked_up", oid, o["ready_at"] - 1), 409, "not_ready")
    assert api.get(f"/couriers/{cid}", OPS).json() == c


# ------------------------------------------------------------------ reading the past

def test_as_of_validation(t, dispatched):
    o, cid, at = dispatched(at=100)
    hi = t.get("/summary", OPS).json()["at"]
    for bad in ("-1", str(hi + 1), "x", "1.5", "", "1e2"):
        err(t.c.get("/summary", params={"as_of": bad},
                    headers={"Authorization": f"Bearer {OPS}"}), 422, "validation_failed")
        err(t.c.get(f"/orders/{o['order_id']}", params={"as_of": bad},
                    headers={"Authorization": f"Bearer {OPS}"}), 422, "validation_failed")
    # path id is checked before as_of
    err(t.c.get("/orders/nope", params={"as_of": "x"},
                headers={"Authorization": f"Bearer {OPS}"}), 404, "not_found")
    # another customer's order is still 404 with as_of
    err(t.c.get(f"/orders/{o['order_id']}", params={"as_of": "100"},
                headers={"Authorization": "Bearer utok2"}), 404, "not_found")
    assert t.get("/summary", OPS, as_of=0).status_code == 200
    assert t.get("/summary", OPS, as_of=hi).json() == t.get("/summary", OPS).json()


def test_as_of_order_and_summary_views(t, dispatched):
    o, cid, at = dispatched(at=100, price=3333)
    oid = o["order_id"]
    pu = max(at + 1, o["ready_at"])
    assert t.report(cid, "picked_up", oid, pu).status_code == 200
    assert t.report(cid, "delivered", oid, pu + 50).status_code == 200
    t.tick(pu + 60)
    view = lambda a: t.get(f"/orders/{oid}", OPS, as_of=a)  # noqa: E731
    err(view(99), 404, "not_found")
    v = view(100).json()
    assert v["picked_up_at"] is None and v["delivered_at"] is None
    if at > 100:
        assert v["status"] == "placed" and v["courier_id"] is None and v["dispatched_at"] is None
    v = view(at).json()
    assert v["status"] == "dispatched" and v["courier_id"] == cid and v["dispatched_at"] == at
    v = view(pu).json()
    assert v["status"] == "picked_up" and v["picked_up_at"] == pu and v["delivered_at"] is None
    v = view(pu + 49).json()
    assert v["status"] == "picked_up"
    v = view(pu + 50).json()
    assert v["status"] == "delivered" and v["delivered_at"] == pu + 50
    assert t.get(f"/orders/{oid}", "utok1", as_of=pu).json()["status"] == "picked_up"
    s0 = t.get("/summary", OPS, as_of=99).json()
    assert s0["at"] == 99 and s0["accepted"] == 0 and s0["delivered"] == 0 and s0["value"] == 0
    s1 = t.get("/summary", OPS, as_of=pu + 49).json()
    assert s1["accepted"] == 1 and s1["delivered"] == 0 and s1["restaurant_total"] == 0
    s2 = t.get("/summary", OPS, as_of=pu + 50).json()
    assert s2["delivered"] == 1 and s2["value"] == 3333 and s2["restaurant_total"] == 3333 * 70 // 100


def test_as_of_counts_lost_orders_by_then(t, dispatched):
    o, cid, at = dispatched(at=100, price=3333)
    cut = o["promised_by"] + 1800
    t.tick(cut + 120)
    assert t.get("/summary", OPS, as_of=cut).json()["value"] == 0
    assert t.get("/summary", OPS, as_of=cut + 1).json()["value"] == -(3333 // 2)
