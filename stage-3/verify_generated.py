"""Audit generated Stage 3 days directly against the official world model.

Usage: python verify_generated.py KICKOFF [seed orders couriers]
"""

import json
from pathlib import Path
import sys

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


scenarios = ([(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))]
             if len(sys.argv) > 2 else
             [(2, 24, 3), (3, 60, 4), (5, 120, 8), (7, 300, 20),
              (11, 800, 10), (13, 3000, 40), (17, 3000, 120)])
for seed, count, couriers in scenarios:
    day = world.make_day(seed, orders=count, couriers=couriers,
                         restaurants=max(2, min(120, count // 3)), stage=3)
    direct = Direct()
    played = world.World(day, direct, stage=3)
    played.play()
    world.audit(played)
    print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                      "value": played.result.value, "accepted": len(played.result.orders),
                      "refused": played.result.refused, "calls": direct.calls,
                      "audit": "pass"}), flush=True)
