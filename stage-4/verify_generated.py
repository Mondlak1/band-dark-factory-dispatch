"""Audit generated Stage 4 days directly against the official world model.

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
starting_control = "starting_control" in sys.argv[5:]
if starting_control:
    # Independent, deliberately simple Stage 4 starting-policy reading. It
    # keeps the same service/publication code so this is a policy control,
    # not the Reviewer's private reference implementation.
    policy.PLANNING_WINDOW = 10**9
    policy.admission_threshold = lambda state: 75
    original_plan_value = policy.plan_value
    def sunk_held_value(*args, **kwargs):
        kwargs["allow_held_late"] = True
        return original_plan_value(*args, **kwargs)
    policy.plan_value = sunk_held_value
    service_module.reoptimize_after_report = lambda *args, **kwargs: False
    service_module.repair_unheld_pair_after_report = lambda *args, **kwargs: False
    service_module.small_fleet_exchange = service_module.choose
if threshold is not None:
    service_module.choose = lambda state, order_id, at: policy.choose(
        state, order_id, at, threshold_percent=threshold)
for seed, count, couriers in scenarios:
    day = world.make_day(seed, orders=count, couriers=couriers, stage=4)
    direct = Direct()
    played = world.World(day, direct, stage=4)
    played.play()
    world.audit(played)
    accepted = list(played.result.orders.values())
    live = [item for item in accepted if item["cancelled_at"] is None]
    ceiling = sum(item["price"] for item in day["orders"])
    refused_loss = ceiling - sum(item["price"] for item in accepted)
    outcome = {"on_time": 0, "late": 0, "lost": 0}
    by_schedule = {"scheduled": {"on_time": 0, "late": 0, "lost": 0},
                   "immediate": {"on_time": 0, "late": 0, "lost": 0}}
    for item in live:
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
                      "starting_control": starting_control,
                      "value": played.result.value, "accepted": len(played.result.orders),
                      "cancelled": len(accepted) - len(live),
                      "two_restaurant": sum(item["second_restaurant_id"] is not None
                                            for item in accepted),
                      "offline_couriers": sum(item["offline"] for item in played.couriers.values()),
                      "mistakes_undone": len(played._mistakes),
                      "refused": played.result.refused, "calls": direct.calls,
                      "ceiling": ceiling, "refused_loss": refused_loss,
                      "accepted_value_loss": ceiling - refused_loss - played.result.value,
                      "outcome": outcome,
                      "outcome_by_schedule": by_schedule,
                      "audit": "pass"}), flush=True)
