"""Reviewer contract tests for Dispatch stage 1 (spec §2-§11), one requirement per test."""
from __future__ import annotations

import concurrent.futures as cf

import pytest

from conftest import OPS, Api, err, town

# ---------------------------------------------------------------- §4 health, reset


def test_health(api):
    assert api.get("/health").status_code == 200


def test_reset_returns_204_and_clears(t):
    assert t.order(100).status_code == 201
    assert t.reset(town()).status_code == 204
    assert t.get("/orders", OPS).json() == {"orders": [], "has_more": False}
    s = t.get("/summary", OPS).json()
    assert s["at"] == 0 and s["accepted"] == 0 and s["value"] == 0
    c = t.get("/couriers/c1", OPS).json()
    want = {"courier_id": "c1", "status": "idle", "location": {"x": 90, "y": 100},
            "order_id": None, "delivered_count": 0, "capacity": 1, "order_ids": [], "route": [],
            "shift": None, "offline": False}
    assert {k: c.get(k, "(missing)") for k in want} == want


@pytest.mark.parametrize("mutate", [
    lambda b: b["couriers"].append(dict(b["couriers"][0])),                    # dup courier id
    lambda b: b["customers"][1].update(token=b["customers"][0]["token"]),      # dup token
    lambda b: b["couriers"][0].update(token="utok1"),                          # token shared across kinds
    lambda b: b.update(ops_token="ctok1"),                                     # ops token = courier token
    lambda b: b["restaurants"][0].update(restaurant_id=""),                    # empty id
    lambda b: b.update(ops_token=""),                                          # empty token
    lambda b: b.pop("ops_token"),                                              # missing
    lambda b: b.update(extra=1),                                               # unknown field
    lambda b: b["couriers"][0]["location"].update(x=400),                      # out of map
    lambda b: b["couriers"][0]["location"].update(z=1),                        # unknown nested field
    lambda b: b["restaurants"][0].update(prep_seconds="600"),                  # wrong type
    lambda b: b["restaurants"][0].update(prep_seconds=-1),                     # negative
    lambda b: b["restaurants"].append(dict(b["restaurants"][0])),              # dup restaurant
])
def test_invalid_reset_is_422_and_changes_nothing(t, mutate):
    o = t.order(100).json()["order"]
    body = town()
    mutate(body)
    r = t.reset(body)
    err(r, 422, "validation_failed")
    assert t.get(f"/orders/{o['order_id']}", "utok1").status_code == 200
    assert t.get("/summary", OPS).json()["accepted"] == 1


def test_reset_rejects_non_json(api):
    r = api.c.post("/_test/reset", content=b"{nope", headers={"Content-Type": "application/json"})
    err(r, 422, "validation_failed")

# ---------------------------------------------------------------- §5 callers


def test_auth_missing_and_unknown_token(t):
    err(t.get("/summary"), 401, "unauthenticated")
    err(t.get("/summary", "bogus"), 401, "unauthenticated")
    r = t.post("/orders", None, {"restaurant_id": "r1", "dropoff": {"x": 1, "y": 1},
                                 "price": 5000, "at": 1})
    err(r, 401, "unauthenticated")
    r = t.c.get("/summary", headers={"Authorization": "Basic " + OPS})
    err(r, 401, "unauthenticated")


@pytest.mark.parametrize("token,method,path", [
    ("ctok1", "POST", "/orders"), (OPS, "POST", "/orders"),
    ("utok1", "POST", "/ticks"), ("ctok1", "POST", "/ticks"),
    ("utok1", "GET", "/summary"), ("ctok1", "GET", "/summary"),
    ("utok1", "GET", "/ledger"), ("ctok1", "GET", "/ledger"),
    ("utok1", "GET", "/orders"), ("ctok1", "GET", "/orders"),
    ("utok1", "GET", "/couriers/c1"), ("ctok2", "GET", "/couriers/c1"),
    ("utok1", "POST", "/couriers/c1/reports"), (OPS, "POST", "/couriers/c1/reports"),
    ("ctok2", "POST", "/couriers/c1/reports"),
])
def test_forbidden(t, token, method, path):
    body = {"at": 5} if path == "/ticks" else (
        {"event": "picked_up", "order_id": "x", "at": 5} if "reports" in path else
        {"restaurant_id": "r1", "dropoff": {"x": 1, "y": 1}, "price": 5000, "at": 5})
    r = t.post(path, token, body) if method == "POST" else t.get(path, token)
    err(r, 403, "forbidden")


def test_courier_reads_own_record_and_ops_reads_any(t):
    assert t.get("/couriers/c1", "ctok1").status_code == 200
    assert t.get("/couriers/c2", OPS).status_code == 200
    err(t.get("/couriers/nope", OPS), 404, "not_found")


def test_other_customers_order_is_404_and_courier_cannot_read_orders(t):
    o = t.order(100).json()["order"]
    assert t.get(f"/orders/{o['order_id']}", "utok1").json()["order_id"] == o["order_id"]
    err(t.get(f"/orders/{o['order_id']}", "utok2"), 404, "not_found")
    err(t.get("/orders/nope", "utok1"), 404, "not_found")
    assert t.get(f"/orders/{o['order_id']}", OPS).status_code == 200
    err(t.get(f"/orders/{o['order_id']}", "ctok1"), 403, "forbidden")

# ---------------------------------------------------------------- §4 check order


def test_order_token_before_permission_before_path_before_body(t):
    # 401 beats everything
    err(t.post("/couriers/nope/reports", "bad", {"zzz": 1}, key=None), 401, "unauthenticated")
    # 403 beats unknown path id and invalid body and missing key
    err(t.post("/couriers/nope/reports", "ctok1", {"zzz": 1}, key=None), 403, "forbidden")
    err(t.post("/couriers/c2/reports", "ctok1", {"zzz": 1}, key=None), 403, "forbidden")
    err(t.post("/orders", "ctok1", {"zzz": 1}, key=None), 403, "forbidden")
    # 404 for an unknown path id (GET has no body)
    err(t.get("/orders/nope", OPS), 404, "not_found")


def test_body_before_key_before_stale_before_state(t):
    # missing key with a valid body
    err(t.post("/ticks", OPS, {"at": 10}, key=None), 422, "validation_failed")
    err(t.post("/ticks", OPS, {"at": 10}, key=""), 422, "validation_failed")
    err(t.post("/ticks", OPS, {"at": 10}, key="k" * 201), 422, "validation_failed")
    assert t.post("/ticks", OPS, {"at": 10}, key="k" * 200).status_code == 200
    # a used key with an invalid body is 422, not reuse
    assert t.tick(100, key="K1").status_code == 200
    err(t.post("/ticks", OPS, {"at": "x"}, key="K1"), 422, "validation_failed")
    # a used key with a different valid body and a stale `at` is reuse, not stale
    assert t.tick(200, key="K2").status_code == 200
    err(t.tick(150, key="K1"), 409, "idempotency_key_reuse")
    # exact repeat of K1 (at=100 now stale) returns the original
    again = t.tick(100, key="K1")
    assert again.status_code == 200
    # stale before state: wrong order with stale at
    # stage 3: a report is stale only against the courier's previous report / dispatched_at
    err(t.report("c1", "picked_up", "nope", 150), 409, "wrong_order")
    err(t.tick(150), 409, "stale_time")
    err(t.report("c1", "picked_up", "nope", 250), 409, "wrong_order")


def test_unknown_restaurant_in_body_is_422(t):
    err(t.order(100, rid="r9"), 422, "validation_failed")


# ---------------------------------------------------------------- §6 validation

def _ord(**over):
    b = {"restaurant_id": "r1", "dropoff": {"x": 110, "y": 100}, "price": 8400, "at": 100}
    b.update(over)
    return b


@pytest.mark.parametrize("body", [
    _ord(price=999), _ord(price=100001), _ord(price=True), _ord(price=8400.5),
    _ord(price="8400"), _ord(price=None), _ord(at=-1), _ord(at=1.5), _ord(at="1"), _ord(at=True),
    _ord(dropoff={"x": 400, "y": 1}), _ord(dropoff={"x": -1, "y": 1}),
    _ord(dropoff={"x": 1}), _ord(dropoff={"x": 1, "y": 1, "z": 1}), _ord(dropoff=[1, 1]),
    _ord(dropoff={"x": 1.0, "y": 1}), _ord(restaurant_id=1), _ord(extra=1),
    {"dropoff": {"x": 1, "y": 1}, "price": 8400, "at": 1},
    {"restaurant_id": "r1", "price": 8400, "at": 1},
    {"restaurant_id": "r1", "dropoff": {"x": 1, "y": 1}, "at": 1},
    {"restaurant_id": "r1", "dropoff": {"x": 1, "y": 1}, "price": 8400},
    [], "x", None,
])
def test_order_validation(t, body):
    err(t.post("/orders", "utok1", body), 422, "validation_failed")


def test_order_bounds_accepted(t):
    for i, b in enumerate([_ord(price=1000, at=1), _ord(price=100000, at=2),
                           _ord(dropoff={"x": 399, "y": 399}, at=3),
                           _ord(dropoff={"x": 0, "y": 0}, at=4), _ord(at=4)]):
        r = t.post("/orders", "utok1", b)
        assert r.status_code in (201, 409), (i, r.text)
        if r.status_code == 409:
            err(r, 409, "no_capacity")


def test_malformed_json_is_422(t):
    err(t.post("/orders", "utok1", raw=b"{not json"), 422, "validation_failed")
    err(t.post("/ticks", OPS, raw=b""), 422, "validation_failed")


@pytest.mark.parametrize("body", [
    {"event": "lost", "order_id": "x", "at": 5}, {"event": "picked_up", "order_id": 1, "at": 5},
    {"event": "picked_up", "order_id": "x"}, {"order_id": "x", "at": 5},
    {"event": "picked_up", "order_id": "x", "at": 5, "extra": 1},
    {"event": "picked_up", "at": 5},
])
def test_report_validation(t, body):
    err(t.post("/couriers/c1/reports", "ctok1", body), 422, "validation_failed")


@pytest.mark.parametrize("body", [{}, {"at": -1}, {"at": 1, "x": 1}, {"at": 1.0}, {"at": "1"}])
def test_tick_validation(t, body):
    err(t.post("/ticks", OPS, body), 422, "validation_failed")

# ---------------------------------------------------------------- §3 time


def test_stale_time_and_equal_at(t):
    assert t.tick(100).status_code == 200
    err(t.tick(99), 409, "stale_time")
    assert t.tick(100).status_code == 200
    assert t.get("/summary", OPS).json()["at"] == 100


def test_refusals_do_not_advance_time(t):
    assert t.tick(100).status_code == 200
    err(t.report("c1", "picked_up", "nope", 5000), 409, "wrong_order")
    err(t.post("/ticks", OPS, {"at": 6000, "bad": 1}), 422, "validation_failed")
    assert t.get("/summary", OPS).json()["at"] == 100
    assert t.tick(200).status_code == 200


def test_stale_time_changes_nothing(t):
    assert t.tick(1000).status_code == 200
    err(t.order(500), 409, "stale_time")
    assert t.get("/summary", OPS).json()["accepted"] == 0
    assert t.get("/orders", OPS).json()["orders"] == []

# ---------------------------------------------------------------- §6 orders


def test_order_fields_and_times(t):
    r = t.order(3605, x=130, y=118, price=8400)
    assert r.status_code == 201, r.text
    body = r.json()
    o = body["order"]
    assert set(body) == {"order", "dispatches"} or {"order", "dispatches"} <= set(body)
    assert o["placed_at"] == 3605 and o["ready_at"] == 4205
    assert o["promised_by"] == 4205 + 20 * (30 + 18) + 900
    assert o["customer_id"] == "u1" and o["restaurant_id"] == "r1" and o["price"] == 8400
    assert o["dropoff"] == {"x": 130, "y": 118}
    assert o["picked_up_at"] is None and o["delivered_at"] is None
    if body["dispatches"]:
        assert body["dispatches"] == [{"courier_id": o["courier_id"], "order_id": o["order_id"]}] \
            or [{k: d[k] for k in ("courier_id", "order_id")} for d in body["dispatches"]] == \
            [{"courier_id": o["courier_id"], "order_id": o["order_id"]}]
        assert o["status"] == "dispatched" and o["dispatched_at"] == 3605
    else:
        assert o["status"] == "placed" and o["courier_id"] is None and o["dispatched_at"] is None
    assert t.get(f"/orders/{o['order_id']}", "utok1").json() == o


def test_list_order_pagination_and_filters(t):
    ids = []
    for i, at in enumerate([10, 10, 20, 30, 30]):
        r = t.order(at, x=100 + i, token=f"utok{1 + i % 2}")
        assert r.status_code == 201
        ids.append((at, r.json()["order"]["order_id"]))
    want = [i for _, i in sorted(ids)]
    got = t.get("/orders", OPS).json()
    assert [o["order_id"] for o in got["orders"]] == want and got["has_more"] is False
    p1 = t.get("/orders", OPS, limit=2).json()
    assert [o["order_id"] for o in p1["orders"]] == want[:2] and p1["has_more"] is True
    p2 = t.get("/orders", OPS, limit=2, after=want[1]).json()
    assert [o["order_id"] for o in p2["orders"]] == want[2:4] and p2["has_more"] is True
    p3 = t.get("/orders", OPS, limit=2, after=want[3]).json()
    assert [o["order_id"] for o in p3["orders"]] == want[4:] and p3["has_more"] is False
    p4 = t.get("/orders", OPS, after=want[4]).json()
    assert p4 == {"orders": [], "has_more": False}
    for st in ("placed", "dispatched", "picked_up", "delivered"):
        rows = t.get("/orders", OPS, status=st).json()["orders"]
        assert all(o["status"] == st for o in rows)
    assert len(t.get("/orders", OPS, limit=200).json()["orders"]) == 5
    assert len(t.get("/orders", OPS, limit=1).json()["orders"]) == 1


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"limit": "x"},
                                    {"limit": -1}, {"status": "lost"}, {"after": "nope"}])
def test_list_bad_params(t, params):
    err(t.get("/orders", OPS, **params), 422, "validation_failed")
    if "status" not in params:
        err(t.get("/ledger", OPS, **params), 422, "validation_failed")


def test_order_ids_unique_across_many(t):
    seen = set()
    for i in range(30):
        r = t.order(10 + i, x=100 + i, price=1000 + i)
        if r.status_code == 201:
            oid = r.json()["order"]["order_id"]
            assert isinstance(oid, str) and oid and oid not in seen
            seen.add(oid)

# ---------------------------------------------------------------- §7 reports


def test_report_refusal_order(t, dispatched):
    o, cid, at = dispatched(at=100)
    other = "c2" if cid == "c1" else "c1"
    oid = o["order_id"]
    # courier with no order: wrong_order
    err(t.report(other, "picked_up", oid, at), 409, "wrong_order")
    err(t.report(other, "delivered", oid, at), 409, "wrong_order")
    # unknown id
    err(t.report(cid, "picked_up", "nope", at), 409, "wrong_order")
    # to_pickup reporting delivered: wrong_state
    err(t.report(cid, "delivered", oid, o["ready_at"] + 10), 409, "wrong_state")
    # before ready: not_ready
    err(t.report(cid, "picked_up", oid, o["ready_at"] - 1), 409, "not_ready")
    c = t.get(f"/couriers/{cid}", OPS).json()
    assert c["status"] == "to_pickup" and c["order_id"] == oid
    r = t.report(cid, "picked_up", oid, o["ready_at"])
    assert r.status_code == 200, r.text
    c = r.json()["courier"]
    assert c["status"] == "to_dropoff" and c["location"] == {"x": 100, "y": 100}
    # picked_up again while to_dropoff: wrong_state (before any not_ready)
    err(t.report(cid, "picked_up", oid, o["ready_at"] + 1), 409, "wrong_state")
    r = t.report(cid, "delivered", oid, o["ready_at"] + 200)
    assert r.status_code == 200
    c = r.json()["courier"]
    assert c == {"courier_id": cid, "status": "idle", "location": {"x": 110, "y": 100},
                 "order_id": None, "delivered_count": 1} or (
        c["status"] == "idle" and c["delivered_count"] == 1)
    # after delivery the courier has no order: wrong_order
    err(t.report(cid, "delivered", oid, o["ready_at"] + 300), 409, "wrong_order")


def test_delivered_split_ledger_summary(t, dispatched):
    o, cid, at = dispatched(at=100, x=140, y=130, price=3333)
    oid = o["order_id"]
    assert t.report(cid, "picked_up", oid, o["ready_at"]).status_code == 200
    assert t.report(cid, "delivered", oid, o["ready_at"] + 50).status_code == 200
    restaurant = 3333 * 70 // 100
    courier = min(600 + 10 * 70, 3333 - restaurant)
    want = {"order_id": oid, "courier_id": cid, "restaurant_id": "r1", "price": 3333,
            "restaurant": restaurant, "courier": courier,
            "platform": 3333 - restaurant - courier}
    led = t.get("/ledger", OPS).json()
    assert led["has_more"] is False and [{k: e[k] for k in want} for e in led["entries"]] == [want]
    s = t.get("/summary", OPS).json()
    assert s == {"at": o["ready_at"] + 50, "accepted": 1, "delivered": 1, "value": 3333,
                 "restaurant_total": restaurant, "courier_total": courier,
                 "platform_total": want["platform"]} or all(
        s[k] == v for k, v in {"at": o["ready_at"] + 50, "accepted": 1, "delivered": 1,
                               "value": 3333, "restaurant_total": restaurant,
                               "courier_total": courier,
                               "platform_total": want["platform"]}.items())
    rec = t.get(f"/orders/{oid}", "utok1").json()
    assert rec["status"] == "delivered" and rec["delivered_at"] == o["ready_at"] + 50


@pytest.mark.parametrize("late,expect", [(0, 3333), (1, 3333 * 1799 // 1800),
                                         (900, 3333 * 900 // 1800), (1800, 0),
                                         (1801, -(3333 // 2))])
def test_value_boundaries(t, dispatched, late, expect):
    o, cid, at = dispatched(at=100, price=3333)
    oid = o["order_id"]
    assert t.report(cid, "picked_up", oid, o["ready_at"]).status_code == 200
    assert t.report(cid, "delivered", oid, o["promised_by"] + late).status_code == 200
    assert t.get("/summary", OPS).json()["value"] == expect


def test_undelivered_order_value_cutoff_is_strict_and_frozen(t, dispatched):
    o, cid, at = dispatched(at=100, price=3333)
    oid = o["order_id"]
    cut = o["promised_by"] + 1800
    assert t.tick(cut).status_code == 200
    assert t.get("/summary", OPS).json()["value"] == 0
    assert t.tick(cut + 1).status_code == 200
    assert t.get("/summary", OPS).json()["value"] == -(3333 // 2)
    assert t.report(cid, "picked_up", oid, cut + 2).status_code == 200
    assert t.report(cid, "delivered", oid, cut + 3).status_code == 200
    s = t.get("/summary", OPS).json()
    assert s["value"] == -(3333 // 2) and s["delivered"] == 1


def test_delivered_then_redispatch_in_same_response(t):
    t.reset({**town(1, 1)})
    a = t.order(100, x=110).json()
    b = t.order(110, rid="r2", x=140)
    assert b.status_code in (201, 409)
    if b.status_code != 201:
        pytest.skip("second order refused")
    oa = a["order"]["order_id"]
    ob = b.json()["order"]["order_id"]
    # get a dispatched
    now = 110
    while t.get("/couriers/c1", OPS).json()["order_id"] is None:
        now += 60
        t.tick(now)
    first = t.get("/couriers/c1", OPS).json()["order_id"]
    rec = t.get(f"/orders/{first}", OPS).json()
    pu = max(now, rec["ready_at"])
    assert t.report("c1", "picked_up", first, pu).status_code == 200
    r = t.report("c1", "delivered", first, pu + 200).json()
    nxt = ob if first == oa else oa
    if r["dispatches"]:
        assert r["dispatches"] == [{"courier_id": "c1", "order_id": nxt}] or \
            [(d["courier_id"], d["order_id"]) for d in r["dispatches"]] == [("c1", nxt)]
        c = r["courier"]
        assert c["status"] == "to_pickup" and c["order_id"] == nxt
        loc = t.get(f"/orders/{first}", OPS).json()["dropoff"]
        assert c["location"] == loc and c["delivered_count"] == 1
        assert t.get(f"/orders/{nxt}", OPS).json()["dispatched_at"] == pu + 200

# ---------------------------------------------------------------- §10 retries


def test_replay_returns_first_response_exactly(t):
    r1 = t.order(100, key="same")
    r2 = t.order(100, key="same")
    assert (r1.status_code, r1.json()) == (r2.status_code, r2.json())
    assert len(t.get("/orders", OPS).json()["orders"]) == 1
    # a different body with the same key
    err(t.order(101, key="same"), 409, "idempotency_key_reuse")
    # after time moves on the replay still answers the original
    assert t.tick(5000).status_code == 200
    r3 = t.order(100, key="same")
    assert (r3.status_code, r3.json()) == (r1.status_code, r1.json())


def test_replay_of_refusal_and_tick(t):
    r1 = t.report("c1", "picked_up", "nope", 50, key="rk")
    err(r1, 409, "wrong_order")
    assert t.tick(60, key="tk").status_code == 200
    r2 = t.report("c1", "picked_up", "nope", 50, key="rk")
    assert (r2.status_code, r2.json()) == (409, r1.json())
    a = t.tick(60, key="tk")
    t.tick(120)
    b = t.tick(60, key="tk")
    assert a.status_code == b.status_code == 200 and a.json() == b.json()


def test_keys_are_scoped_to_caller(t):
    a = t.order(100, key="shared", token="utok1")
    b = t.order(100, key="shared", token="utok2")
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["order"]["order_id"] != b.json()["order"]["order_id"]
    assert t.tick(100, key="shared").status_code == 200


def test_keys_scoped_to_caller_even_when_ids_contain_separators(api):
    body = town()
    body["customers"] = [{"customer_id": "u1", "token": "ta"},
                         {"customer_id": "u1:x", "token": "tb"}]
    assert api.reset(body).status_code == 204
    a = api.order(10, token="ta", key="x:k")
    b = api.order(10, token="tb", key="k")
    assert a.status_code == 201
    assert b.status_code in (201, 409), b.text
    if b.status_code == 201:
        assert b.json()["order"]["customer_id"] == "u1:x", b.text
        assert b.json()["order"]["order_id"] != a.json()["order"]["order_id"]


def test_replay_does_not_duplicate_dispatch_or_ledger(t, dispatched):
    o, cid, at = dispatched(at=100)
    oid = o["order_id"]
    assert t.report(cid, "picked_up", oid, o["ready_at"], key="p").status_code == 200
    d1 = t.report(cid, "delivered", oid, o["ready_at"] + 10, key="d")
    d2 = t.report(cid, "delivered", oid, o["ready_at"] + 10, key="d")
    assert d1.json() == d2.json()
    assert len(t.get("/ledger", OPS).json()["entries"]) == 1
    assert t.get(f"/couriers/{cid}", OPS).json()["delivered_count"] == 1


def test_concurrent_identical_requests_have_one_effect(t):
    body = {"restaurant_id": "r1", "dropoff": {"x": 120, "y": 100}, "price": 5000, "at": 100}

    def go(_):
        a = Api()
        try:
            r = a.post("/orders", "utok1", body, key="conc")
            return r.status_code, r.json()
        finally:
            a.c.close()
    with cf.ThreadPoolExecutor(50) as ex:
        res = list(ex.map(go, range(50)))
    assert len({str(r) for r in res}) == 1, res[:3]
    assert len(t.get("/orders", OPS).json()["orders"]) == 1


def test_concurrent_distinct_orders_keep_invariants(t):
    t.reset(town(10, 5))

    def go(i):
        a = Api()
        try:
            r = a.post("/orders", f"utok{1 + i % 5}", {
                "restaurant_id": "r1" if i % 2 else "r2",
                "dropoff": {"x": 100 + i, "y": 120}, "price": 5000, "at": 100})
            return r.status_code, r.json()
        finally:
            a.c.close()
    with cf.ThreadPoolExecutor(50) as ex:
        res = list(ex.map(go, range(50)))
    assert all(s in (201, 409) for s, _ in res), [r for r in res if r[0] not in (201, 409)][:3]
    ids = [b["order"]["order_id"] for s, b in res if s == 201]
    assert len(ids) == len(set(ids))
    disp = [d for s, b in res if s == 201 for d in b["dispatches"]]
    assert len({d["courier_id"] for d in disp}) == len(disp)
    assert len({d["order_id"] for d in disp}) == len(disp)
    rows = t.get("/orders", OPS, limit=200).json()["orders"]
    assert len(rows) == len(ids)
    busy = [o["courier_id"] for o in rows if o["courier_id"]]
    assert len(busy) == len(set(busy)) == len(disp)


# ---------------------------------------------------------------- §11 state transfer

def _snapshot(api):
    return (api.get("/orders", OPS, limit=200).json(), api.get("/ledger", OPS).json(),
            api.get("/summary", OPS).json(),
            [api.get(f"/couriers/c{i}", OPS).json() for i in (1, 2)])


def test_export_import_round_trip(t, dispatched):
    o, cid, at = dispatched(at=100)
    oid = o["order_id"]
    assert t.report(cid, "picked_up", oid, o["ready_at"], key="p1").status_code == 200
    first = t.report(cid, "delivered", oid, o["ready_at"] + 5, key="d1")
    t.order(o["ready_at"] + 6, x=120, key="o2")
    before = _snapshot(t)
    doc = t.c.get("/_test/export")
    assert doc.status_code == 200
    doc = doc.json()
    assert t.reset(town()).status_code == 204
    r = t.c.post("/_test/import", json=doc)
    assert r.status_code == 204, r.text
    assert _snapshot(t) == before
    again = t.report(cid, "delivered", oid, o["ready_at"] + 5, key="d1")
    assert again.json() == first.json()
    err(t.tick(o["ready_at"] + 5), 409, "stale_time")


@pytest.mark.parametrize("doc", [{}, [], {"orders": []}, "x", {"version": 999}])
def test_import_foreign_document_is_422_and_changes_nothing(t, doc):
    t.order(100)
    before = _snapshot(t)
    r = t.c.post("/_test/import", json=doc)
    err(r, 422, "validation_failed")
    assert _snapshot(t) == before


def test_import_tampered_document_is_422(t):
    t.order(100)
    doc = t.c.get("/_test/export").json()
    before = _snapshot(t)
    if isinstance(doc, dict):
        tampered = dict(doc)
        tampered["unexpected_field_xyz"] = 1
        r = t.c.post("/_test/import", json=tampered)
        err(r, 422, "validation_failed")
        assert _snapshot(t) == before


def test_unknown_token_after_reset(t):
    t.reset({**town(), "ops_token": "new-ops"})
    err(t.get("/summary", OPS), 401, "unauthenticated")
    assert t.get("/summary", "new-ops").status_code == 200


def test_id_comparison_is_by_character(t):
    """Order list sorts by placed_at, then order_id as strings."""
    for i in range(12):
        t.order(50, x=100 + i, price=1000 + i)
    rows = t.get("/orders", OPS, limit=200).json()["orders"]
    keys = [(o["placed_at"], o["order_id"]) for o in rows]
    assert keys == sorted(keys)

