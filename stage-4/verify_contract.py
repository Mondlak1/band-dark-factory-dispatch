"""Adversarial Stage 2 checks for validation, retry scope and route freezing."""

import copy
import json
import tempfile

from model import ApiError
from service import Service, error_response
from storage import Store


def call(service, method, path, body=None, token=None, key=None, query=""):
    try:
        return service.handle(method, path, query,
                              "Bearer " + token if token else None,
                              json.dumps(body).encode() if body is not None else b"", key)
    except ApiError as exc:
        return error_response(exc)


seed = {"restaurants": [{"restaurant_id": "r", "location": {"x": 10, "y": 10},
                         "prep_seconds": 600}],
        "couriers": [{"courier_id": "c", "location": {"x": 10, "y": 10},
                      "capacity": 2, "token": "courier"}],
        "customers": [{"customer_id": "u1", "token": "one"},
                      {"customer_id": "u1:x", "token": "two"}],
        "ops_token": "ops"}
order_body = {"restaurant_id": "r", "dropoff": {"x": 11, "y": 10},
              "price": 8400, "at": 100}

with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    assert call(service, "POST", "/_test/reset", seed)[0] == 204
    for invalid in (0, 5, True):
        changed = copy.deepcopy(seed)
        changed["couriers"][0]["capacity"] = invalid
        assert call(service, "POST", "/_test/reset", changed)[0] == 422
        assert call(service, "GET", "/couriers/c", token="ops")[1]["capacity"] == 2

    first = call(service, "POST", "/orders", order_body, "one", "x:k")
    second = call(service, "POST", "/orders", order_body, "two", "k")
    assert first[0] == second[0] == 201, (first, second)
    first_id, second_id = (answer[1]["order"]["order_id"] for answer in (first, second))
    assert first_id != second_id
    assert first[1]["order"]["customer_id"] == "u1"
    assert second[1]["order"]["customer_id"] == "u1:x"
    assert call(service, "GET", f"/orders/{first_id}", token="two")[0] == 404

    courier = call(service, "GET", "/couriers/c", token="courier")[1]
    assert courier["capacity"] == 2 and courier["order_ids"] == [first_id, second_id]
    pinned = courier["route"][0]
    assert pinned == {"order_id": first_id, "action": "pickup"}
    assert call(service, "POST", "/couriers/c/reports",
                {"event": "picked_up", "order_id": "unknown", "at": 100},
                "courier", "wrong-order")[1]["error"]["code"] == "wrong_order"
    assert call(service, "POST", "/couriers/c/reports",
                {"event": "picked_up", "order_id": second_id, "at": 100},
                "courier", "wrong-state")[1]["error"]["code"] == "wrong_state"
    assert call(service, "POST", "/couriers/c/reports",
                {"event": "picked_up", "order_id": first_id, "at": 100},
                "courier", "not-ready")[1]["error"]["code"] == "not_ready"
    assert call(service, "GET", "/couriers/c", token="ops")[1]["route"][0] == pinned
    assert call(service, "GET", "/summary", token="ops")[1]["at"] == 100

    third_body = dict(order_body, dropoff={"x": 12, "y": 10})
    third = call(service, "POST", "/orders", third_body, "one", "third")
    assert third[0] in (201, 409), third
    assert call(service, "GET", "/couriers/c", token="ops")[1]["route"][0] == pinned
    assert call(service, "POST", "/ticks", {"at": 200}, "ops", "tick")[0] == 200
    assert call(service, "POST", "/orders", order_body, "one", "x:k") == first
    assert call(service, "POST", "/orders", order_body, "two", "k") == second
    assert call(service, "GET", "/summary", token="ops")[1]["accepted"] == 2 + (third[0] == 201)

print(json.dumps({"capacity_validation": "pass", "caller_scoped_retries": "pass",
                  "report_refusal_order": "pass", "next_stop_frozen": "pass"}))
