"""Measure how much of Stage 2 stop-pair search the Phase 1 cap can see."""

import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import world  # noqa: E402
import service  # noqa: E402
from verify_scenarios import Direct  # noqa: E402


original = service.choose
observations = []


def observed_choose(state, order_id, at):
    available = 0
    visited = 0
    total = 0
    for cid in sorted(state["couriers"]):
        courier = state["couriers"][cid]
        count = len(state["queues"][cid])
        first = 1 if courier["route"] else 0
        pairs = (count + 1 - first) * (count + 2 - first) // 2
        total += pairs
        if available + pairs <= 3000:
            visited += 1
        available += pairs
    observations.append((total, visited))
    return original(state, order_id, at)


service.choose = observed_choose
seed, orders, couriers = map(int, sys.argv[2:5])
day = world.make_day(seed, orders=orders, couriers=couriers,
                     restaurants=max(2, min(120, orders // 3)), stage=2)
with tempfile.TemporaryDirectory() as directory:
    direct = Direct(directory)
    played = world.World(day, direct, stage=2)
    while played.step():
        pass
    world.audit(played)
    counts = sorted(x for x, _ in observations)
    coverage = sorted(x for _, x in observations)
    print(json.dumps({"seed": seed, "orders": orders, "couriers": couriers,
                      "value": played.result.value,
                      "placements": len(observations),
                      "pair_counts": {"median": counts[len(counts) // 2],
                                      "max": counts[-1],
                                      "over_3000": sum(x > 3000 for x in counts)},
                      "couriers_within_first_3000_pairs":
                          {"min": coverage[0], "median": coverage[len(coverage) // 2]},
                      "slowest_seconds": direct.slowest}))
