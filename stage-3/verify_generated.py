"""Audit generated Stage 3 days directly against the official world model.

Usage: python verify_generated.py KICKOFF [seed orders couriers [threshold_percent]]

The optional threshold is an experiment override. The default uses the
production policy. The official generator's default 120 restaurants are used.
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))
import world  # noqa: E402

import policy  # noqa: E402
import service as service_module  # noqa: E402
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
threshold = (int(sys.argv[5]) if len(sys.argv) > 5 and
             sys.argv[5] != "default" else None)
if len(sys.argv) > 6 and sys.argv[6] == "no_repair":
    service_module.repair_unheld_pair_after_report = lambda *args, **kwargs: False
if threshold is not None:
    service_module.choose = lambda state, order_id, at: policy.choose(
        state, order_id, at, threshold_percent=threshold)
for seed, count, couriers in scenarios:
    day = world.make_day(seed, orders=count, couriers=couriers, stage=3)
    direct = Direct()
    played = world.World(day, direct, stage=3)
    played.play()
    world.audit(played)
    accepted = list(played.result.orders.values())
    ceiling = sum(item["price"] for item in day["orders"])
    refused_loss = ceiling - sum(item["price"] for item in accepted)
    outcome = {"on_time": 0, "late": 0, "lost": 0}
    by_schedule = {"scheduled": {"on_time": 0, "late": 0, "lost": 0},
                   "immediate": {"on_time": 0, "late": 0, "lost": 0}}
    for item in accepted:
        delivered = item["delivered_at"]
        if delivered is None or delivered > item["promised_by"] + 1800:
            label = "lost"
        elif delivered <= item["promised_by"]:
            label = "on_time"
        else:
            label = "late"
        outcome[label] += 1
        by_schedule["scheduled" if item["scheduled_for"] is not None else "immediate"][label] += 1
    print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                      "threshold_percent": threshold,
                      "value": played.result.value, "accepted": len(played.result.orders),
                      "refused": played.result.refused, "calls": direct.calls,
                      "ceiling": ceiling, "refused_loss": refused_loss,
                      "accepted_value_loss": ceiling - refused_loss - played.result.value,
                      "outcome": outcome,
                      "outcome_by_schedule": by_schedule,
                      "audit": "pass"}), flush=True)
