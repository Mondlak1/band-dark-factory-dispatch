"""Adversarial Stage 1 sequences against the service core and a fresh store."""

import json
import tempfile

from model import ApiError
from service import Service, error_response
from storage import Store


def send(service, method, path, body=None, token=None, key=None):
    try:
        return service.handle(method, path, "", "Bearer " + token if token else None,
                              json.dumps(body).encode() if body is not None else b"", key)
    except ApiError as exc:
        return error_response(exc)


def code(result):
    return result[1]["error"]["code"]


with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    seed = {"restaurants": [{"restaurant_id": "r", "location": {"x": 10, "y": 10},
                             "prep_seconds": 600}],
            "couriers": [{"courier_id": "c", "location": {"x": 10, "y": 10},
                          "token": "courier"}],
            "customers": [{"customer_id": "u", "token": "customer"},
                          {"customer_id": "v", "token": "other"}],
            "ops_token": "ops"}
    assert send(service, "POST", "/_test/reset", seed)[0] == 204
    order_body = {"restaurant_id": "r", "dropoff": {"x": 11, "y": 10},
                  "price": 8400, "at": 100}
    assert code(send(service, "POST", "/orders", {**order_body, "extra": 1},
                     "bad", "first")) == "unauthenticated"
    assert code(send(service, "POST", "/orders", {**order_body, "extra": 1},
                     "ops", "first")) == "forbidden"
    assert code(send(service, "POST", "/orders", {**order_body, "extra": 1},
                     "customer", "first")) == "validation_failed"
    first = send(service, "POST", "/orders", order_body, "customer", "first")
    assert first[0] == 201
    order_id = first[1]["order"]["order_id"]
    assert code(send(service, "GET", "/orders/" + order_id, token="other")) == "not_found"
    assert code(send(service, "POST", "/orders", {**order_body, "at": 101},
                     "customer", "first")) == "idempotency_key_reuse"
    assert code(send(service, "POST", "/couriers/c/reports",
                     {"event": "delivered", "order_id": order_id, "at": 700},
                     "courier", "wrong-state")) == "wrong_state"
    assert code(send(service, "POST", "/couriers/c/reports",
                     {"event": "picked_up", "order_id": "unknown", "at": 700},
                     "courier", "wrong-order")) == "wrong_order"
    assert code(send(service, "POST", "/couriers/c/reports",
                     {"event": "picked_up", "order_id": order_id, "at": 699},
                     "courier", "not-ready")) == "not_ready"
    assert send(service, "POST", "/couriers/c/reports",
                {"event": "picked_up", "order_id": order_id, "at": 700},
                "courier", "pickup")[0] == 200
    assert send(service, "POST", "/couriers/c/reports",
                {"event": "delivered", "order_id": order_id, "at": 720},
                "courier", "delivery")[0] == 200
    assert code(send(service, "POST", "/ticks", {"at": 500}, "ops", "stale")) == "stale_time"
    assert send(service, "POST", "/orders", order_body, "customer", "first") == first
    exported = send(service, "GET", "/_test/export")[1]
    assert send(service, "POST", "/_test/reset", seed)[0] == 204
    assert send(service, "POST", "/_test/import", exported)[0] == 204
    assert send(service, "POST", "/orders", order_body, "customer", "first") == first
    assert send(service, "GET", "/ledger", token="ops")[1]["entries"][0]["price"] == 8400
    reopened = Service(Store(directory))
    assert send(reopened, "POST", "/orders", order_body, "customer", "first") == first
    assert send(reopened, "GET", "/summary", token="ops")[1]["delivered"] == 1
    print("adversarial contract and durable retry: pass")
