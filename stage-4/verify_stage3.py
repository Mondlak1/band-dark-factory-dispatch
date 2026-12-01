"""Focused Stage 3 time, route, history and restart checks."""

import json
import tempfile

from model import ApiError, value
from service import Service, error_response
from storage import Store


def request(service, method, path, body=None, token=None, key=None, query=""):
    raw = json.dumps(body).encode() if body is not None else b""
    try:
        return service.handle(method, path, query,
                              f"Bearer {token}" if token else None, raw, key)
    except ApiError as exc:
        return error_response(exc)


seed = {
    "restaurants": [{"restaurant_id": "r", "location": {"x": 0, "y": 0},
                     "prep_seconds": 100}],
    "couriers": [{"courier_id": "c", "location": {"x": 0, "y": 0},
                  "token": "tc", "shift": {"start": 9000, "end": 12000}}],
    "customers": [{"customer_id": "u", "token": "tu"}],
    "ops_token": "to",
    "traffic": [{"from": 0, "seconds_per_block": 20},
                {"from": 10000, "seconds_per_block": 32}],
}

with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    assert request(service, "POST", "/_test/reset", seed)[0] == 204
    bad = {"restaurant_id": "r", "dropoff": {"x": 1, "y": 0},
           "price": 8400, "at": 100, "scheduled_for": 199}
    assert request(service, "POST", "/orders", bad, "tu", "bad")[0] == 422
    body = dict(bad, scheduled_for=10000)
    placed = request(service, "POST", "/orders", body, "tu", "place")
    assert placed[0] == 201, placed
    order = placed[1]["order"]
    oid = order["order_id"]
    assert order["ready_at"] == 10000 and order["promised_by"] == 10932
    assert order["scheduled_for"] == 10000 and order["eta"] is None
    assert not placed[1]["dispatches"]
    assert request(service, "POST", "/ticks", {"at": 8200}, "to", "t8200")[1]["dispatches"] == []
    tick = request(service, "POST", "/ticks", {"at": 9000}, "to", "t9000")
    assert tick[1]["dispatches"] == [{"courier_id": "c", "order_id": oid}], tick
    live = request(service, "GET", f"/orders/{oid}", token="to")[1]
    assert live["eta"] == 10032, live
    assert request(service, "POST", "/ticks", {"at": 11000}, "to", "t11000")[0] == 200
    picked = request(service, "POST", "/couriers/c/reports",
                     {"event": "picked_up", "order_id": oid, "at": 10000}, "tc", "pick")
    assert picked[0] == 200 and service.store.state["at"] == 11000, picked
    live = request(service, "GET", f"/orders/{oid}", token="to")[1]
    assert live["eta"] == 11032, live
    assert request(service, "POST", "/ticks", {"at": 14000}, "to", "t14000")[0] == 200
    assert request(service, "GET", "/summary", token="to")[1]["value"] == -4200
    delivered = request(service, "POST", "/couriers/c/reports",
                        {"event": "delivered", "order_id": oid, "at": 11032}, "tc", "deliver")
    assert delivered[0] == 200 and service.store.state["at"] == 14000, delivered
    assert request(service, "GET", f"/orders/{oid}", token="to")[1]["eta"] is None
    past = request(service, "GET", f"/orders/{oid}", token="to", query="as_of=10900")[1]
    assert past["status"] == "picked_up" and past["eta"] is None, past
    assert request(service, "GET", "/summary", token="to")[1]["value"] == value(service.store.state["orders"][oid], 11032)
    assert request(service, "POST", "/couriers/c/reports",
                   {"event": "picked_up", "order_id": oid, "at": 9999}, "tc", "stale")[1]["error"]["code"] == "stale_time"
    exported = request(service, "GET", "/_test/export")[1]
    service.store.db.close()
    restored = Service(Store(directory))
    assert request(restored, "POST", "/couriers/c/reports",
                   {"event": "delivered", "order_id": oid, "at": 11032}, "tc", "deliver") == delivered
    assert request(restored, "POST", "/_test/import", exported)[0] == 204
    assert request(restored, "GET", "/summary", token="to")[1]["delivered"] == 1
    restored.store.db.close()

with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    changing = {
        "restaurants": [{"restaurant_id": "r", "location": {"x": 10, "y": 0},
                         "prep_seconds": 0}],
        "couriers": [{"courier_id": "c", "location": {"x": 0, "y": 0},
                      "token": "tc"}],
        "customers": [{"customer_id": "u", "token": "tu"}],
        "ops_token": "to",
        "traffic": [{"from": 0, "seconds_per_block": 20},
                    {"from": 600, "seconds_per_block": 30}],
    }
    assert request(service, "POST", "/_test/reset", changing)[0] == 204
    status, answer = request(service, "POST", "/orders",
                             {"restaurant_id": "r", "dropoff": {"x": 11, "y": 0},
                              "price": 8400, "at": 590}, "tu", "cross-traffic")
    assert status == 201, answer
    order = answer["order"]
    assert order["promised_by"] == 1510 and order["eta"] == 820, order
    service.store.db.close()

print("stage-3 focused checks passed")
