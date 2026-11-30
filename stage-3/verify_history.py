"""Check as-of reads, signed round trips, and Stage 1 export migration."""

import json
from pathlib import Path
import subprocess
import sys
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
                         "prep_seconds": 0}],
        "couriers": [{"courier_id": "c", "location": {"x": 10, "y": 10},
                      "token": "tc"}],
        "customers": [{"customer_id": "u", "token": "tu"}], "ops_token": "to"}
order_body = {"restaurant_id": "r", "dropoff": {"x": 11, "y": 10},
              "price": 8400, "at": 100}

with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    assert call(service, "POST", "/_test/reset", seed)[0] == 204
    placed = call(service, "POST", "/orders", order_body, "tu", "placed-once")
    assert placed[0] == 201, placed
    oid = placed[1]["order"]["order_id"]
    assert call(service, "GET", f"/orders/{oid}", token="to", query="as_of=101")[0] == 422
    assert call(service, "POST", "/ticks", {"at": 400}, "to", "advance")[0] == 200
    assert call(service, "GET", f"/orders/{oid}", token="to", query="as_of=99")[0] == 404
    assert call(service, "GET", "/summary", token="to", query="as_of=99")[1]["accepted"] == 0
    assert call(service, "GET", "/summary", token="to", query="as_of=100")[1]["accepted"] == 1
    assert call(service, "GET", "/summary", token="to", query="as_of=401")[0] == 422
    assert call(service, "GET", f"/orders/{oid}", token="to", query="as_of=nope")[0] == 422
    pickup = call(service, "POST", "/couriers/c/reports",
                  {"event": "picked_up", "order_id": oid, "at": 400}, "tc", "pick")
    assert pickup[0] == 200, pickup
    assert call(service, "GET", f"/orders/{oid}", token="to", query="as_of=100")[1]["status"] == "dispatched"
    delivered = call(service, "POST", "/couriers/c/reports",
                     {"event": "delivered", "order_id": oid, "at": 500}, "tc", "drop")
    assert delivered[0] == 200, delivered
    assert call(service, "GET", "/summary", token="to", query="as_of=499")[1]["delivered"] == 0
    final = call(service, "GET", "/summary", token="to")[1]
    assert final["delivered"] == 1
    exported = call(service, "GET", "/_test/export")[1]
    with tempfile.TemporaryDirectory() as restored_dir:
        restored = Service(Store(restored_dir))
        assert call(restored, "POST", "/_test/import", exported)[0] == 204
        assert call(restored, "GET", "/summary", token="to")[1] == final
        assert call(restored, "POST", "/orders", order_body,
                    "tu", "placed-once") == placed
        exported["signature"] = "0" * 64
        assert call(restored, "POST", "/_test/import", exported)[0] == 422
        assert call(restored, "GET", "/summary", token="to")[1] == final

stage1 = Path(__file__).resolve().parents[1] / "stage-1"
legacy_program = """
import json, tempfile
from service import Service
from storage import Store
seed = {seed!r}
order_body = {order_body!r}
with tempfile.TemporaryDirectory() as directory:
    service = Service(Store(directory))
    service.handle('POST', '/_test/reset', '', None, json.dumps(seed).encode(), None)
    placed = service.handle('POST', '/orders', '', 'Bearer tu',
                            json.dumps(order_body).encode(), 'placed-once')
    exported = service.handle('GET', '/_test/export', '', None, b'', None)[1]
    print(json.dumps({{'placed': placed, 'exported': exported}}))
""".format(seed=seed, order_body=order_body)
legacy = json.loads(subprocess.run([sys.executable, "-c", legacy_program],
                                   cwd=stage1, check=True, capture_output=True,
                                   text=True).stdout)
with tempfile.TemporaryDirectory() as directory:
    upgraded = Service(Store(directory))
    assert call(upgraded, "POST", "/_test/import", legacy["exported"])[0] == 204
    assert call(upgraded, "POST", "/orders", order_body,
                "tu", "placed-once") == tuple(legacy["placed"])
    record = call(upgraded, "GET", "/couriers/c", token="to")[1]
    assert record["capacity"] == 1 and len(record["order_ids"]) == 1, record
    assert len(record["route"]) == 2, record
    oid = record["order_ids"][0]
    assert call(upgraded, "POST", "/couriers/c/reports",
                {"event": "picked_up", "order_id": oid, "at": 100},
                "tc", "legacy-pick")[0] == 200
    assert call(upgraded, "POST", "/couriers/c/reports",
                {"event": "delivered", "order_id": oid, "at": 120},
                "tc", "legacy-drop")[0] == 200
    ledger = call(upgraded, "GET", "/ledger", token="to")[1]["entries"]
    assert ledger[0]["courier"] == 610, ledger
    assert call(upgraded, "GET", "/summary", token="to")[1]["delivered"] == 1

print(json.dumps({"as_of": "pass", "stage2_roundtrip": "pass",
                  "stage1_upgrade_and_retry": "pass"}))
