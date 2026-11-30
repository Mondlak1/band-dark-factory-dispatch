"""Logged in-process strategy experiments over the published day generator.

Run from stage-1: python experiments/run.py <kickoff> <threshold|late|immediate|swap>
The 12 accepted-floor runs in runs.jsonl supply the baseline for every tuning case.
"""

import json
import pathlib
import sys
import tempfile
import time

STAGE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGE))
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import service as service_module  # noqa: E402
import world  # noqa: E402
from verify_scenarios import Direct  # noqa: E402
from policies import immediate, swap, threshold  # noqa: E402

LOG = pathlib.Path(__file__).resolve().parent / "runs.jsonl"
CORE = ((300, 20), (800, 10), (1500, 60), (3000, 120))
SEEDS = (1001, 1002)


def baselines():
    rows = [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines()]
    return {(row["seed"], row["orders"], row["couriers"]): row
            for row in rows if row["family"] == "floor"}


def cases(group):
    if group == "threshold":
        fractions = ((0, 1), (1, 4), (2, 5), (1, 2), (3, 5),
                     (7, 10), (3, 4), (4, 5), (9, 10), (1, 1))
        for fraction in fractions:
            yield {"fraction": list(fraction), "late_limit": 1800}, threshold(fraction)
    elif group == "late":
        for fraction in ((1, 2), (3, 4)):
            for late_limit in (600, 900, 1200, 2400, 3600):
                yield {"fraction": list(fraction), "late_limit": late_limit}, threshold(fraction, late_limit)
    elif group == "immediate":
        for fraction in ((0, 1), (1, 2)):
            for priority in ("value", "eta"):
                yield {"fraction": list(fraction), "priority": priority}, immediate(fraction, priority)
    elif group == "swap":
        for fraction in ((0, 1), (1, 4), (1, 2), (3, 4)):
            yield {"fraction": list(fraction), "shortlist": 8,
                   "budget_seconds": 0.012}, swap(fraction, 8, 0.012)
    else:
        raise SystemExit("group must be threshold, late, immediate or swap")


def run_one(group, params, chooser, seed, count, couriers, floor):
    day = world.make_day(seed, orders=count, couriers=couriers)
    row = {"family": group, "revision": "experimental-uncommitted", "params": params,
           "seed": seed, "orders": count, "couriers": couriers,
           "baseline": floor["value"], "ceiling": floor["ceiling"]}
    prior = service_module.choose
    service_module.choose = chooser
    try:
        with tempfile.TemporaryDirectory() as directory:
            client = Direct(directory)
            began = time.perf_counter()
            try:
                played = world.World(day, client)
                played.play()
                world.audit(played)
                result = played.result
                row.update(value=result.value, accepted=len(result.orders),
                           refused=result.refused,
                           late=sum(order["delivered_at"] is not None and
                                    order["delivered_at"] > order["promised_by"]
                                    for order in result.orders.values()))
                score = 100 * (result.value - floor["value"]) / (floor["ceiling"] - floor["value"])
                row.update(score_unclamped=round(score, 4),
                           score=round(min(100, max(0, score)), 4))
            except Exception as exc:  # failed experiments score zero, then get discarded
                row.update(value=None, score_unclamped=None, score=0.0,
                           broke=f"{type(exc).__name__}: {exc}"[:300])
            row.update(slowest_seconds=round(client.slowest, 4),
                       elapsed_seconds=round(time.perf_counter() - began, 2))
    finally:
        service_module.choose = prior
    return row


if __name__ == "__main__":
    group = sys.argv[2]
    floor_map = baselines()
    with LOG.open("a", encoding="utf-8") as log:
        for params, chooser in cases(group):
            for seed in SEEDS:
                for count, couriers in CORE:
                    row = run_one(group, params, chooser, seed, count, couriers,
                                  floor_map[(seed, count, couriers)])
                    line = json.dumps(row, separators=(",", ":"))
                    log.write(line + "\n")
                    log.flush()
                    print(line, flush=True)
