"""Measure the service's SQLite WAL commit path inside a constrained container.

Run through `verify_sync_canary_docker.py`, which binds the same host disk path
used by the service. Docker's writable image layer has different latency.
"""

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, "/app")
from storage import Store


SAMPLES = 150_000
PAYLOAD = b"x" * 4096

with tempfile.TemporaryDirectory(dir=os.environ.get("CANARY_BASE")) as directory:
    store = Store(directory)
    db = store.db
    mode = db.execute("PRAGMA synchronous").fetchone()[0]
    assert mode == 1, f"expected SQLite NORMAL (1), got {mode}"
    db.execute("CREATE TABLE canary (body BLOB NOT NULL)")
    worst = 0.0
    over_tenth = 0
    started = time.perf_counter()
    for _ in range(SAMPLES):
        began = time.perf_counter()
        with db:
            db.execute("INSERT INTO canary (body) VALUES (?)", (PAYLOAD,))
        elapsed = time.perf_counter() - began
        worst = max(worst, elapsed)
        over_tenth += elapsed > 0.1
    duration = time.perf_counter() - started
    db.close()
print(json.dumps({"synchronous": "NORMAL", "commits": SAMPLES,
                  "elapsed_seconds": round(duration, 3),
                  "over_0_1_seconds": over_tenth,
                  "worst_seconds": round(worst, 6)}), flush=True)
assert over_tenth == 0
