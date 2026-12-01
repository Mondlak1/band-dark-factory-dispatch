"""Replay the accepted Stage 4 floor to measure where attainable value is lost.

These seven public replays are diagnostic controls, outside the later 240-run
improvement budget. Run from stage-4 with the official kickoff directory as argv[1].
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent
sys.path.insert(0, str(STAGE))
sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import world  # noqa: E402
from model import reset_state  # noqa: E402
from service import Service  # noqa: E402
from verify_scenarios import Direct as Adapter  # noqa: E402


class MemoryStore:
    def __init__(self):
        self.state = reset_state({"restaurants": [], "couriers": [],
                                  "customers": [], "ops_token": "unconfigured"})

    def save(self, state):
        self.state = state

    def save_delta(self, state, *args):
        self.state = state


class Direct(Adapter):
    def __init__(self):
        self.service = Service(MemoryStore())
        self.calls = 0
        self.slowest = 0.0


CASES = ((5701, 3000, 120, "default"), (5702, 3000, 120, "default"),
         (5703, 3000, 40, "scarce"), (5704, 300, 20, "small"),
         (5705, 800, 10, "scarce"), (5706, 5000, 200, "max"),
         (5707, 1500, 60, "medium"))


def on_shift(courier, at):
    shift = courier.get("shift")
    return shift is None or shift["start"] <= at < shift["end"]


def period(at, length):
    if length * .12 <= at < length * .26:
        return "lunch_traffic"
    if length * .58 <= at < length * .80:
        return "dinner_traffic"
    return "other"


def run(seed, count, couriers, kind):
    day = world.make_day(seed, orders=count, couriers=couriers, stage=4)
    direct = Direct()
    played = world.World(day, direct, stage=4)
    played.play()
    world.audit(played)
    accepted = list(played.result.orders.values())
    accepted_indices = {item["index"] for item in accepted}
    ceiling = sum(item["price"] for item in day["orders"])
    refused_price = sum(item["price"] for i, item in enumerate(day["orders"])
                        if i not in accepted_indices)
    cancelled = [item for item in accepted if item["cancelled_at"] is not None]
    cancelled_price = sum(item["price"] for item in cancelled)
    live = [item for item in accepted if item["cancelled_at"] is None]
    live_price = sum(item["price"] for item in live)
    timing_loss = live_price - played.result.value
    assert ceiling - played.result.value == refused_price + cancelled_price + timing_loss
    outcome = {name: {"count": 0, "price": 0} for name in
               ("on_time", "late", "lost")}
    for item in live:
        delivered = item["delivered_at"]
        name = ("lost" if delivered is None or delivered > item["promised_by"] + 1800
                else "on_time" if delivered <= item["promised_by"] else "late")
        outcome[name]["count"] += 1
        outcome[name]["price"] += item["price"]
    buckets = {name: {"orders": 0, "refused": 0, "refused_price": 0}
               for name in ("lunch_traffic", "dinner_traffic", "other")}
    for i, item in enumerate(day["orders"]):
        bucket = buckets[period(item["at"], day["length"])]
        bucket["orders"] += 1
        if i not in accepted_indices:
            bucket["refused"] += 1
            bucket["refused_price"] += item["price"]
    shift = {name: sum(on_shift(c, at) for c in day["reset"]["couriers"])
             for name, at in (("lunch", int(day["length"] * .18)),
                              ("dinner", int(day["length"] * .68)),
                              ("midday", int(day["length"] * .42)))}
    return {"at_utc": datetime.now(timezone.utc).isoformat(),
            "tree_sha": "3b15572bf6e8fc00a601cbb4ca9dc1699e793109",
            "seed": seed, "orders": count, "couriers": couriers, "kind": kind,
            "value": played.result.value, "ceiling": ceiling,
            "accepted": len(accepted), "refused": played.result.refused,
            "cancelled": len(cancelled), "outcome": outcome,
            "loss": {"refused_price": refused_price,
                     "cancelled_price": cancelled_price,
                     "live_timing": timing_loss},
            "periods": buckets, "on_shift": shift,
            "calls": direct.calls, "audit": "pass"}


if __name__ == "__main__":
    output = HERE / "diagnosis.jsonl"
    if output.exists():
        raise SystemExit(f"Refusing to overwrite {output}")
    for case in CASES:
        result = run(*case)
        with output.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(result, separators=(",", ":")) + "\n")
        print(json.dumps(result, separators=(",", ":")), flush=True)
