"""Score the accepted floor and account for the gap to an all-on-time day.

Run from stage-1 with the official kickoff path as argument. Uses the published
world.make_day generator and a fresh SQLite directory for every scenario.
"""

import json
import pathlib
import sys
import tempfile
import time
from contextlib import contextmanager

STAGE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGE))
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import world  # noqa: E402
import service as service_module  # noqa: E402
from policy import choose as floor_choose  # noqa: E402
from verify_scenarios import Direct  # noqa: E402

SCENARIOS = ((300, 20), (800, 10), (1500, 60),
             (3000, 40), (3000, 120), (5000, 200))
LOG = pathlib.Path(__file__).resolve().parent / "runs.jsonl"


@contextmanager
def use_floor_policy():
    prior = service_module.choose
    service_module.choose = floor_choose
    try:
        yield
    finally:
        service_module.choose = prior


def measure(seed, count, couriers):
    day = world.make_day(seed, orders=count, couriers=couriers)
    with use_floor_policy(), tempfile.TemporaryDirectory() as directory:
        client = Direct(directory)
        began = time.perf_counter()
        played = world.World(day, client)
        played.play()
        world.audit(played)
        accepted = list(played.result.orders.values())
        accepted_indexes = {order["index"] for order in accepted}
        refused_price = sum(order["price"] for index, order in enumerate(day["orders"])
                            if index not in accepted_indexes)
        on_time = late = very_late = unfinished = 0
        late_loss = lost_loss = 0
        for order in accepted:
            delivered = order["delivered_at"]
            if delivered is None:
                unfinished += 1
                lost_loss += order["price"] + order["price"] // 2
            elif delivered <= order["promised_by"]:
                on_time += 1
            elif delivered <= order["promised_by"] + 1800:
                late += 1
                late_loss += order["price"] - world.value(order["price"],
                                                           order["promised_by"], delivered)
            else:
                very_late += 1
                lost_loss += order["price"] + order["price"] // 2
        ceiling = sum(order["price"] for order in day["orders"])
        row = {"family": "floor", "revision": "6a4a5e4e3fc214e0925f14005287f6285d1dc4f0",
               "seed": seed, "orders": count, "couriers": couriers,
               "value": played.result.value, "baseline": played.result.value,
               "ceiling": ceiling, "score": 0.0,
               "accepted": len(accepted), "refused": played.result.refused,
               "on_time": on_time, "late": late, "very_late": very_late,
               "unfinished": unfinished, "refused_price": refused_price,
               "late_loss": late_loss, "lost_loss": lost_loss,
               "slowest_seconds": round(client.slowest, 4),
               "elapsed_seconds": round(time.perf_counter() - began, 2)}
        assert ceiling - row["value"] == refused_price + late_loss + lost_loss
        return row


if __name__ == "__main__":
    with LOG.open("a", encoding="utf-8") as log:
        for seed in (1001, 1002):
            for count, couriers in SCENARIOS:
                result = measure(seed, count, couriers)
                line = json.dumps(result, separators=(",", ":"))
                log.write(line + "\n")
                log.flush()
                print(line, flush=True)
