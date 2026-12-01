"""Focused cancellation, offline, undo, two-pickup and recovery checks."""

import json
import tempfile

from model import ApiError
from service import Service, error_response
from storage import Store


def call(service, method, path, body=None, token=None, key=None, query=""):
    raw = json.dumps(body).encode() if body is not None else b""
    try:
        return service.handle(method, path, query,
                              f"Bearer {token}" if token else None, raw, key)
    except ApiError as exc:
        return error_response(exc)


def reset(service, couriers):
    return call(service, "POST", "/_test/reset", {
        "restaurants": [
            {"restaurant_id": "r1", "location": {"x": 0, "y": 0}, "prep_seconds": 0},
            {"restaurant_id": "r2", "location": {"x": 1, "y": 0}, "prep_seconds": 0}],
        "couriers": couriers,
        "customers": [{"customer_id": "u1", "token": "tu1"},
                      {"customer_id": "u2", "token": "tu2"}],
        "ops_token": "ops"})


def place(service, key, at=0, **extra):
    return call(service, "POST", "/orders", {
        "restaurant_id": "r1", "dropoff": {"x": 2, "y": 0},
        "price": 18000, "at": at, **extra}, "tu1", key)


with tempfile.TemporaryDirectory() as directory:
    store = Store(directory)
    service = Service(store)
    courier = {"courier_id": "c1", "location": {"x": 0, "y": 0},
               "capacity": 2, "token": "tc1"}
    assert reset(service, [courier])[0] == 204
    future = place(service, "future", 100, scheduled_for=5000)
    assert future[0] == 201 and future[1]["order"]["status"] == "placed"
    oid = future[1]["order"]["order_id"]
    cancel = call(service, "POST", f"/orders/{oid}/cancel", {"at": 200}, "tu1", "cancel")
    assert cancel[0] == 200 and cancel[1]["order"]["status"] == "cancelled", cancel
    assert call(service, "POST", f"/orders/{oid}/cancel", {"at": 200}, "tu1", "cancel") == cancel
    assert call(service, "POST", f"/orders/{oid}/cancel", {"at": 201}, "tu2", "foreign")[0] == 404
    assert call(service, "GET", "/summary", token="ops")[1]["cancelled"] == 1
    assert call(service, "GET", f"/orders/{oid}", token="ops", query="as_of=150")[1]["status"] == "placed"
    assert call(service, "GET", "/summary", token="ops", query="as_of=150")[1]["cancelled"] == 0
    assert call(service, "POST", "/orders", {
        "restaurant_id": "r1", "second_restaurant_id": "r1",
        "dropoff": {"x": 2, "y": 0}, "price": 18000, "at": 210}, "tu1", "bad-second")[0] == 422

    two = place(service, "two", 220, second_restaurant_id="r2")
    assert two[0] == 201, two
    oid = two[1]["order"]["order_id"]
    assert two[1]["order"]["second_ready_at"] == 220
    assert two[1]["order"]["promised_by"] == 220 + 20 + 20 + 900
    route = service.store.state["couriers"]["c1"]["route"]
    assert sorted(stop["action"] for stop in route) == ["dropoff", "pickup", "second_pickup"]
    first_action = route[0]["action"]
    first_event = "picked_up" if first_action == "pickup" else "second_picked_up"
    first = call(service, "POST", "/couriers/c1/reports",
                 {"event": first_event, "order_id": oid, "at": 220}, "tc1", "first")
    assert first[0] == 200 and service.store.state["orders"][oid]["status"] == "dispatched", first
    assert first[1]["courier"]["status"] == "to_pickup", first
    assert call(service, "POST", "/couriers/c1/reports",
                {"event": "undo", "order_id": "wrong", "at": 230}, "tc1", "wrong")[1]["error"]["code"] == "wrong_order"
    undo = call(service, "POST", "/couriers/c1/reports",
                {"event": "undo", "order_id": oid, "at": 230}, "tc1", "undo")
    assert undo[0] == 200 and undo[1]["courier"]["route"][0]["action"] == first_action, undo
    past = call(service, "GET", f"/orders/{oid}", token="ops", query="as_of=225")[1]
    assert past["picked_up_at"] is None and past["second_picked_up_at"] is None, past
    assert call(service, "POST", "/couriers/c1/reports",
                {"event": "undo", "order_id": oid, "at": 231}, "tc1", "undo-again")[1]["error"]["code"] == "wrong_state"
    redo = call(service, "POST", "/couriers/c1/reports",
                {"event": first_event, "order_id": oid, "at": 240}, "tc1", "redo")
    assert redo[0] == 200, redo
    assert redo[1]["courier"]["status"] == "to_pickup", redo
    second_action = service.store.state["couriers"]["c1"]["route"][0]["action"]
    second_event = "picked_up" if second_action == "pickup" else "second_picked_up"
    second = call(service, "POST", "/couriers/c1/reports",
                  {"event": second_event, "order_id": oid, "at": 260}, "tc1", "second")
    assert second[0] == 200 and service.store.state["orders"][oid]["status"] == "picked_up", second
    delivered = call(service, "POST", "/couriers/c1/reports",
                     {"event": "delivered", "order_id": oid, "at": 300}, "tc1", "deliver")
    assert delivered[0] == 200 and len(service.store.state["ledger"]) == 1, delivered
    entry = service.store.state["ledger"][0]
    assert entry["restaurant"] + entry["second_restaurant"] + entry["courier"] + entry["platform"] == 18000
    assert entry["second_restaurant_id"] == "r2"
    store.db.close()
    store = Store(directory)
    service = Service(store)
    undo_delivery = call(service, "POST", "/couriers/c1/reports",
                         {"event": "undo", "order_id": oid, "at": 320}, "tc1", "undo-delivery")
    assert undo_delivery[0] == 200 and not service.store.state["ledger"], undo_delivery
    assert service.store.state["couriers"]["c1"]["delivered_count"] == 0
    assert call(service, "GET", "/summary", token="ops")[1]["delivered"] == 0
    exported = call(service, "GET", "/_test/export")[1]
    store.db.close()
    restored_store = Store(directory)
    restored = Service(restored_store)
    assert call(restored, "POST", "/couriers/c1/reports",
                {"event": "undo", "order_id": oid, "at": 320}, "tc1", "undo-delivery") == undo_delivery
    assert call(restored, "POST", "/_test/import", exported)[0] == 204
    again = call(restored, "POST", "/couriers/c1/reports",
                 {"event": "delivered", "order_id": oid, "at": 340}, "tc1", "deliver-again")
    assert again[0] == 200 and len(restored.store.state["ledger"]) == 1, again
    restored_store.db.close()

with tempfile.TemporaryDirectory() as directory:
    store = Store(directory)
    service = Service(store)
    c1 = {"courier_id": "c1", "location": {"x": 0, "y": 0},
          "capacity": 2, "token": "tc1"}
    c2 = {"courier_id": "c2", "location": {"x": 20, "y": 0},
          "capacity": 1, "token": "tc2", "shift": {"start": 5000, "end": 10000}}
    assert reset(service, [c1, c2])[0] == 204
    one = place(service, "one")
    two = place(service, "two")
    assert one[0] == two[0] == 201, (one, two)
    held = list(service.store.state["couriers"]["c1"]["order_ids"])
    assert len(held) == 2, held
    first_id = service.store.state["couriers"]["c1"]["route"][0]["order_id"]
    stop = call(service, "POST", "/couriers/c1/reports",
                {"event": "picked_up", "order_id": first_id, "at": 0}, "tc1", "pick")
    assert stop[0] == 200, stop
    assert call(service, "POST", "/couriers/c1/reports",
                {"event": "offline", "order_id": first_id, "at": 0}, "tc1", "bad-offline")[0] == 422
    offline = call(service, "POST", "/couriers/c1/reports",
                   {"event": "offline", "at": 0}, "tc1", "offline")
    assert offline[0] == 200 and offline[1]["courier"]["offline"], offline
    released_id = next(oid for oid in held if oid != first_id)
    assert service.store.state["orders"][released_id]["status"] == "placed"
    assert service.store.state["orders"][released_id]["courier_id"] is None
    assert call(service, "POST", "/couriers/c1/reports",
                {"event": "offline", "at": 0}, "tc1", "offline-again")[1]["error"]["code"] == "wrong_state"
    tick = call(service, "POST", "/ticks", {"at": 5000}, "ops", "tick")
    assert tick[0] == 200
    assert service.store.state["orders"][released_id]["courier_id"] == "c2"
    store.db.close()

with tempfile.TemporaryDirectory() as directory:
    store = Store(directory)
    service = Service(store)
    assert reset(service, [{"courier_id": "c1", "location": {"x": 0, "y": 0},
                            "capacity": 1, "token": "tc1"}])[0] == 204
    first = place(service, "first")
    second = place(service, "second")
    assert first[0] == second[0] == 201, (first, second)
    first_id, second_id = first[1]["order"]["order_id"], second[1]["order"]["order_id"]
    assert call(service, "POST", "/couriers/c1/reports",
                {"event": "picked_up", "order_id": first_id, "at": 0}, "tc1", "pick-first")[0] == 200
    done = call(service, "POST", "/couriers/c1/reports",
                {"event": "delivered", "order_id": first_id, "at": 40}, "tc1", "deliver-first")
    assert done[0] == 200 and {d["order_id"] for d in done[1]["dispatches"]} == {second_id}, done
    undone = call(service, "POST", "/couriers/c1/reports",
                  {"event": "undo", "order_id": first_id, "at": 40}, "tc1", "undo-first")
    assert undone[0] == 200, undone
    assert service.store.state["orders"][second_id]["status"] == "placed"
    assert service.store.state["orders"][second_id]["dispatched_at"] is None
    assert service.store.state["couriers"]["c1"]["order_ids"] == [first_id]
    assert service.store.state["couriers"]["c1"]["route"][0] == {
        "order_id": first_id, "action": "dropoff"}
    assert not service.store.state["ledger"]
    store.db.close()

print("stage-4 focused checks passed")
