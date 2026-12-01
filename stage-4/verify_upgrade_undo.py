"""A newly imported Stage 3 courier can undo its last stop report."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from service import Service
from storage import Store


fixture = r'''
import json, sys, tempfile
from service import Service
from storage import Store

with tempfile.TemporaryDirectory() as path:
    store = Store(path)
    service = Service(store)
    seed = {"restaurants": [{"restaurant_id": "r", "location": {"x": 2, "y": 0},
                              "prep_seconds": 0}],
            "couriers": [{"courier_id": "c", "location": {"x": 0, "y": 0},
                          "token": "tc"}],
            "customers": [{"customer_id": "u", "token": "tu"}],
            "ops_token": "ops"}
    service.handle("POST", "/_test/reset", "", None, json.dumps(seed).encode(), None)
    status, placed = service.handle("POST", "/orders", "", "Bearer tu",
        json.dumps({"restaurant_id": "r", "dropoff": {"x": 3, "y": 0},
                    "price": 18000, "at": 0}).encode(), "place")
    assert status == 201
    oid = placed["order"]["order_id"]
    status, _ = service.handle("POST", "/couriers/c/reports", "", "Bearer tc",
        json.dumps({"event": "picked_up", "order_id": oid, "at": 40}).encode(), "pick")
    assert status == 200
    if len(sys.argv) > 1 and sys.argv[1] == "deliver":
        status, _ = service.handle("POST", "/couriers/c/reports", "", "Bearer tc",
            json.dumps({"event": "delivered", "order_id": oid, "at": 60}).encode(), "deliver")
        assert status == 200
    export_status, exported = service.handle("GET", "/_test/export", "", None, b"", None)
    assert export_status == 200
    sys.stdout.write(json.dumps(exported))
    store.db.close()
'''

for source_stage in (1, 2, 3):
    source_dir = Path(__file__).resolve().parents[1] / f"stage-{source_stage}"
    for action in ("picked_up", "delivered"):
        args = [sys.executable, "-c", fixture]
        if action == "delivered":
            args.append("deliver")
        source = json.loads(subprocess.run(args, cwd=source_dir,
                                           check=True, capture_output=True, text=True).stdout)
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            service = Service(store)
            status, _ = service.handle("POST", "/_test/import", "", None,
                                       json.dumps(source).encode(), None)
            assert status == 204
            oid = next(iter(store.state["orders"]))
            at = 60 if action == "delivered" else 40
            status, response = service.handle("POST", "/couriers/c/reports", "", "Bearer tc",
                json.dumps({"event": "undo", "order_id": oid, "at": at}).encode(), "undo")
            assert status == 200, (source_stage, action, response)
            order = store.state["orders"][oid]
            assert order["delivered_at"] is None
            assert store.state["couriers"]["c"]["location"] == (
                {"x": 2, "y": 0} if action == "delivered" else {"x": 0, "y": 0})
            assert store.state["couriers"]["c"]["route"][0] == {
                "order_id": oid, "action": "dropoff" if action == "delivered" else "pickup"}
            if action == "picked_up":
                assert order["picked_up_at"] is None
            else:
                assert not store.state["ledger"]
                assert store.state["travel_pay"][oid] == 0
            store.db.close()
        print(f"Stage {source_stage} import then undo {action} passed")
