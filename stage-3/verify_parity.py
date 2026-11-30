"""Paired Stage 3 in-process comparison of insertion and carried exchange.

Usage: python verify_parity.py KICKOFF [seed orders couriers]
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))
import world  # noqa: E402

import policy  # noqa: E402
import service  # noqa: E402
from model import reset_state  # noqa: E402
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
        self.service = service.Service(MemoryStore())
        self.calls = 0
        self.slowest = 0.0


def play(seed, count, couriers, select):
    original = service.choose
    service.choose = select
    try:
        day = world.make_day(seed, orders=count, couriers=couriers,
                             restaurants=max(2, min(120, count // 3)), stage=3)
        direct = Direct()
        played = world.World(day, direct, stage=3)
        played.play()
        world.audit(played)
        return played.result.value, len(played.result.orders), played.result.refused
    finally:
        service.choose = original


cases = ([(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))]
         if len(sys.argv) > 2 else
         [(2, 24, 3), (7, 300, 20), (11, 800, 10),
          (19, 500, 20), (23, 1500, 60)])
exchange = policy.exchange_strategy()
for seed, count, couriers in cases:
    day = world.make_day(seed, orders=count, couriers=couriers,
                         restaurants=max(2, min(120, count // 3)), stage=3)
    ceiling = sum(order["price"] for order in day["orders"])
    floor = play(seed, count, couriers, policy.choose)
    if len(sys.argv) > 5 and sys.argv[5] == "floor":
        print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                          "insertion": floor, "ceiling": ceiling}), flush=True)
        continue
    candidate = play(seed, count, couriers, exchange)
    print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                      "insertion": floor, "exchange": candidate,
                      "ceiling": ceiling, "delta": candidate[0] - floor[0],
                      "unclamped_score": round(100 * (candidate[0]-floor[0]) /
                                               (ceiling-floor[0]), 3)}), flush=True)
