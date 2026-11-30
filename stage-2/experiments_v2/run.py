"""New timestamped Stage 2 tuning against the published generator.

Usage: python run.py /path/to/kickoff
The schedule has 216 scored runs after the room diagnosis post. The separate
holdout adds 24 more. Interrupted runs resume without repeating completed rows.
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

import service  # noqa: E402
import world  # noqa: E402
from model import reset_state  # noqa: E402
from verify_scenarios import Direct as ServiceAdapter  # noqa: E402
from policies import exchange, insertion  # noqa: E402

LOG = Path(__file__).with_name("runs.jsonl")
SIZES = [(300, 20, "small"), (800, 10, "courier-scarce"),
         (1500, 60, "medium"), (3000, 40, "courier-scarce"),
         (3000, 120, "default"), (5000, 200, "maximum")]
CORE = SIZES[:4]
FLOOR = "b9aa8315fc2d0bffe65d3fb64feffb415ac7e0e5"


class MemoryStore:
    """Same Service and policy, with persistence work removed for tuning only."""
    def __init__(self):
        self.state = reset_state({"restaurants": [], "couriers": [],
                                  "customers": [], "ops_token": "unconfigured"})

    def save(self, state):
        self.state = state

    def save_delta(self, state, *args):
        self.state = state


class Direct(ServiceAdapter):
    def __init__(self, _directory):
        self.service = service.Service(MemoryStore())
        self.calls = 0
        self.slowest = 0.0


def variant(family, constants):
    if family == "accepted_floor":
        return None
    if family in ("threshold_sweep", "late_limit_sweep", "immediate_dispatch"):
        return insertion(
            threshold_percent=constants.get("threshold_percent", 75),
            late_limit=constants.get("late_limit", 1800),
            mode="immediate" if family == "immediate_dispatch" else "interleaved")
    if family == "planned_exchange":
        return exchange(move_budget=constants["move_budget"])
    raise ValueError(family)


def signature(row):
    return (row["family"], json.dumps(row["constants"], sort_keys=True),
            row["seed"], row["orders"], row["couriers"])


def scheduled():
    floor_constants = {"threshold_percent": 75, "late_limit": 1800,
                       "evaluation_cap": 5000, "wall_cutoff_seconds": 0.12}
    for seed in (3101, 3102, 3103, 3104):
        for count, couriers, condition in SIZES:
            yield "accepted_floor", floor_constants, seed, count, couriers, condition
    for threshold in (0, 25, 50, 60, 70, 75, 85, 100):
        for seed in (3101, 3102):
            for count, couriers, condition in CORE:
                yield "threshold_sweep", {"threshold_percent": threshold, "late_limit": 1800}, seed, count, couriers, condition
    for late_limit in (600, 900, 1200, 1500, 1800, 2100, 2400, 3000):
        for seed in (3101, 3102):
            for count, couriers, condition in CORE:
                yield "late_limit_sweep", {"threshold_percent": 75, "late_limit": late_limit}, seed, count, couriers, condition
    for threshold in (0, 50, 75, 100):
        for seed in (3101, 3102):
            for count, couriers, condition in CORE:
                yield "immediate_dispatch", {"threshold_percent": threshold, "late_limit": 1800}, seed, count, couriers, condition
    for budget in (16, 32, 64, 128):
        for seed in (3101, 3102):
            for count, couriers, condition in CORE:
                yield "planned_exchange", {"move_budget": budget}, seed, count, couriers, condition


def play(family, constants, seed, count, couriers, condition, baseline):
    day = world.make_day(seed, orders=count, couriers=couriers,
                         restaurants=max(2, min(120, count // 3)), stage=2)
    ceiling = sum(order["price"] for order in day["orders"])
    replacement = variant(family, constants)
    original = service.choose
    if replacement is not None:
        service.choose = replacement
    try:
        with tempfile.TemporaryDirectory() as directory:
            direct = Direct(directory)
            started = time.perf_counter()
            played = world.World(day, direct, stage=2)
            played.play()
            world.audit(played)
            score = played.result.value
            return {"recorded_at": datetime.now(timezone.utc).isoformat(),
                "phase": "tuning", "family": family,
                "revision": FLOOR if family == "accepted_floor" else "experiment-only",
                "seed": seed, "orders": count, "couriers": couriers,
                "resource_condition": condition, "constants": constants,
                "score": score, "baseline_score": baseline if baseline is not None else score,
                "ceiling": ceiling,
                "unclamped_delta": 0.0 if baseline is None or ceiling == baseline else round(100 * (score - baseline) / (ceiling - baseline), 6),
                "accepted": len(played.result.orders), "refused": played.result.refused,
                "calls": direct.calls,
                "slowest_in_process_seconds": round(direct.slowest, 4),
                "elapsed_seconds": round(time.perf_counter() - started, 2),
                "audit": "pass"}
    finally:
        service.choose = original


def main():
    rows = ([json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line]
            if LOG.exists() else [])
    seen = {signature(row) for row in rows}
    baselines = {(row["seed"], row["orders"], row["couriers"]): row["score"]
                 for row in rows if row["family"] == "accepted_floor"}
    count = len(rows)
    tuning_count = sum(row.get("phase") == "tuning" for row in rows)
    for family, constants, seed, orders, couriers, condition in scheduled():
        key = (family, json.dumps(constants, sort_keys=True), seed, orders, couriers)
        if key in seen:
            continue
        baseline = baselines.get((seed, orders, couriers))
        if family != "accepted_floor" and baseline is None:
            raise RuntimeError(f"missing floor for {seed}/{orders}/{couriers}")
        row = play(family, constants, seed, orders, couriers, condition, baseline)
        with LOG.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        baselines[(seed, orders, couriers)] = row["score"] if family == "accepted_floor" else baseline
        seen.add(key)
        count += 1
        tuning_count += 1
        print(json.dumps({"run": count, "family": family, "constants": constants,
                          "seed": seed, "size": f"{orders}/{couriers}",
                          "score": row["score"], "delta": row["unclamped_delta"],
                          "elapsed": row["elapsed_seconds"]}), flush=True)
    print(f"scheduled tuning runs recorded: {tuning_count}", flush=True)
    assert tuning_count == 216, tuning_count


if __name__ == "__main__":
    main()
