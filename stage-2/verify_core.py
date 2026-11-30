"""Small external contract sequence for capacity, routes and shared leg pay."""

import json
import tempfile

from model import travel
from service import Service
from storage import Store


def request(service, method, path, body=None, token=None, key=None):
    return service.handle(method, path, "", "Bearer " + token if token else None,
                          json.dumps(body).encode() if body is not None else b"", key)


with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    seed = {"restaurants": [{"restaurant_id": "r", "location": {"x": 10, "y": 10},
                             "prep_seconds": 0}],
            "couriers": [{"courier_id": "c", "location": {"x": 10, "y": 10},
                          "capacity": 2, "token": "tc"}],
            "customers": [{"customer_id": "u", "token": "tu"}],
            "ops_token": "to"}
    assert request(service, "POST", "/_test/reset", seed)[0] == 204
    orders = []
    for index, x in enumerate((11, 12)):
        status, body = request(service, "POST", "/orders",
                               {"restaurant_id": "r", "dropoff": {"x": x, "y": 10},
                                "price": 8400, "at": 100}, "tu", f"place-{index}")
        assert status == 201, body
        orders.append(body["order"]["order_id"])
        assert "routes" in body
    courier = request(service, "GET", "/couriers/c", token="tc")[1]
    assert courier["capacity"] == 2 and courier["order_ids"] == orders, courier
    assert len(courier["route"]) == 4, courier
    second = orders[1]
    assert request(service, "POST", "/couriers/c/reports",
                   {"event": "picked_up", "order_id": second, "at": 100},
                   "tc", "wrong-first")[1]["error"]["code"] == "wrong_state"
    expected_pay = dict.fromkeys(orders, 0)
    at = 100
    while courier["route"]:
        stop = courier["route"][0]
        order = service.store.state["orders"][stop["order_id"]]
        destination = (seed["restaurants"][0]["location"] if stop["action"] == "pickup"
                       else order["dropoff"])
        onboard = [oid for oid in courier["order_ids"]
                   if service.store.state["orders"][oid]["status"] == "picked_up"]
        blocks = travel(courier["location"], destination) // 20
        for oid in onboard:
            expected_pay[oid] += 10 * blocks // len(onboard)
        at += travel(courier["location"], destination)
        if stop["action"] == "pickup":
            at = max(at, order["ready_at"])
        event = "picked_up" if stop["action"] == "pickup" else "delivered"
        status, body = request(service, "POST", "/couriers/c/reports",
                               {"event": event, "order_id": stop["order_id"], "at": at},
                               "tc", f"report-{at}-{stop['order_id']}-{event}")
        assert status == 200, body
        courier = body["courier"]
        assert courier["route"] == body["routes"][0]["stops"]
    ledger = request(service, "GET", "/ledger", token="to")[1]["entries"]
    assert len(ledger) == 2
    for entry in ledger:
        assert entry["courier"] == 600 + expected_pay[entry["order_id"]], entry
        assert entry["restaurant"] + entry["courier"] + entry["platform"] == entry["price"]
    assert request(service, "GET", "/summary", token="to")[1]["delivered"] == 2
    service = Service(Store(directory))
    assert request(service, "GET", "/couriers/c", token="to")[1]["status"] == "idle"
    print(json.dumps({"capacity": 2, "orders": orders, "ledger": ledger,
                      "restart": "pass"}))
