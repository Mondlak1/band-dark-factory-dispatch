"""Diagnose the repaired Stage 2 floor with the published day generator.

Run before any scheduling-policy change. Every fresh day is audited and logged
with its UTC start time. These diagnostic runs do not count toward tuning.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time

STAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGE))
sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import world  # noqa: E402
from verify_scenarios import Direct  # noqa: E402


FLOOR = "b9aa8315fc2d0bffe65d3fb64feffb415ac7e0e5"
SIZES = ((300, 20, "small"), (800, 10, "courier-scarce"),
         (1500, 60, "medium"), (3000, 40, "courier-scarce"),
         (3000, 120, "default"), (5000, 200, "maximum"))
LOG = Path(__file__).with_name("diagnostics.jsonl")


def outcomes(result, ceiling):
    groups = {name: {"count": 0, "price": 0, "loss": 0}
              for name in ("on_time", "late_1_to_1800", "late_over_1800",
                           "undelivered", "refused")}
    accepted_price = 0
    for order in result.orders.values():
        price = order["price"]
        accepted_price += price
        arrival = order["delivered_at"]
        if arrival is None:
            name = "undelivered"
        elif arrival <= order["promised_by"]:
            name = "on_time"
        elif arrival <= order["promised_by"] + 1800:
            name = "late_1_to_1800"
        else:
            name = "late_over_1800"
        group = groups[name]
        group["count"] += 1
        group["price"] += price
        group["loss"] += price - world.value(price, order["promised_by"], arrival)
    groups["refused"]["count"] = result.refused
    groups["refused"]["price"] = ceiling - accepted_price
    groups["refused"]["loss"] = ceiling - accepted_price
    return groups


def main():
    for seed in (3101, 3102):
        for count, couriers, condition in SIZES:
            day = world.make_day(seed, orders=count, couriers=couriers,
                                 restaurants=max(2, min(120, count // 3)), stage=2)
            ceiling = sum(order["price"] for order in day["orders"])
            with tempfile.TemporaryDirectory() as directory:
                direct = Direct(directory)
                started_at = datetime.now(timezone.utc).isoformat()
                began = time.perf_counter()
                played = world.World(day, direct, stage=2)
                played.play()
                world.audit(played)
                breakdown = outcomes(played.result, ceiling)
                row = {"recorded_at": started_at, "phase": "diagnosis",
                       "family": "accepted_floor", "revision": FLOOR,
                       "seed": seed, "orders": count, "couriers": couriers,
                       "resource_condition": condition, "score": played.result.value,
                       "baseline_score": played.result.value,
                       "baseline_note": "floor proxy; reviewer found exact parity on 12 private HTTP days",
                       "ceiling": ceiling, "outcomes": breakdown,
                       "calls": direct.calls,
                       "slowest_in_process_seconds": round(direct.slowest, 6),
                       "elapsed_seconds": round(time.perf_counter() - began, 3),
                       "audit": "pass"}
                assert sum(group["loss"] for group in breakdown.values()) == ceiling - row["score"]
                with LOG.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
