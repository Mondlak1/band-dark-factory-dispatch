"""Exactly 240 audited Stage 4 Phase 2 scored days: 208 tuning, 32 holdout.

The public diagnosis in diagnosis.jsonl is outside this budget. The holdout
cannot run until the finalist manifest is written from the complete tuning
ledger. Each completed run is appended once for safe process restarts.
"""

from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
STAGE = ROOT.parent
sys.path.insert(0, str(STAGE))
sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))

import policy  # noqa: E402
import service  # noqa: E402
import world  # noqa: E402
from model import reset_state  # noqa: E402
from verify_scenarios import Direct as Adapter  # noqa: E402

SELECTION = json.loads((ROOT / "selection.json").read_text(encoding="utf-8"))
LOG = ROOT / "runs.jsonl"
FINALISTS = ROOT / "finalists.json"
FLOOR = SELECTION["floor_tree_sha"]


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


def variants():
    """The 51 fixed non-floor variants, across ten strategy families."""
    result = []
    for threshold in (55, 65, 70, 75, 80, 85, 90, 95, 100):
        result.append({"family": "starting_admission_sweep", "id": f"admit_{threshold}",
                       "parameters": {"admission": threshold}})
    for price, threshold in ((8400, 75), (8400, 80), (9900, 75), (9900, 80),
                             (12500, 75), (12500, 80), (18000, 75)):
        result.append({"family": "price_sensitive_admission", "id": f"price_{price}_{threshold}",
                       "parameters": {"high_price_floor": price,
                                      "high_price_threshold": threshold}})
    for window in (0, 600, 900, 1200, 2400):
        result.append({"family": "plan_departure_timing", "id": f"window_{window}",
                       "parameters": {"planning_window": window}})
    for window in (0, 600, 900, 2400):
        result.append({"family": "starting_dispatch_window", "id": f"dispatch_{window}",
                       "parameters": {"dispatch_window": window}})
    for seconds in (900, 1200, 1500, 2400):
        result.append({"family": "starting_late_feasibility", "id": f"late_{seconds}",
                       "parameters": {"late_limit": seconds}})
    for budget in (0, 8, 16, 64, 128):
        result.append({"family": "held_route_search", "id": f"route_{budget}",
                       "parameters": {"route_evaluations": budget}})
    for budget in (0, 16, 32, 96, 128):
        result.append({"family": "planned_pair_repair", "id": f"repair_{budget}",
                       "parameters": {"repair_evaluations": budget}})
    for budget in (0, 16, 32, 64, 160):
        result.append({"family": "cross_courier_exchange", "id": f"exchange_{budget}",
                       "parameters": {"exchange_evaluations": budget}})
    for milliseconds in (20, 40, 80, 250):
        result.append({"family": "released_order_replan", "id": f"replan_{milliseconds}",
                       "parameters": {"replan_seconds": milliseconds / 1000}})
    for budget in (64, 128, 512):
        result.append({"family": "two_restaurant_search", "id": f"two_rest_{budget}",
                       "parameters": {"two_rest_evaluations": budget}})
    assert len(result) == 51 and len({v["id"] for v in result}) == 51
    return result


def install(variant):
    """Temporarily apply one bounded variant to the direct decision service."""
    parameters = {} if variant is None else variant["parameters"]
    saved = (policy.PLANNING_WINDOW, policy.DISPATCH_WINDOW, policy.LATE_LIMIT,
             policy.HIGH_PRICE_FLOOR,
             policy.HIGH_PRICE_THRESHOLD, policy.admission_threshold,
             service.reoptimize_after_report, service.repair_unheld_pair_after_report,
             service.small_fleet_exchange, service.replan_orders, service.choose_two)
    if "planning_window" in parameters:
        policy.PLANNING_WINDOW = parameters["planning_window"]
    if "dispatch_window" in parameters:
        policy.DISPATCH_WINDOW = parameters["dispatch_window"]
    if "late_limit" in parameters:
        policy.LATE_LIMIT = parameters["late_limit"]
    if "high_price_floor" in parameters:
        policy.HIGH_PRICE_FLOOR = parameters["high_price_floor"]
        policy.HIGH_PRICE_THRESHOLD = parameters["high_price_threshold"]
    if "admission" in parameters:
        percent = parameters["admission"]
        policy.admission_threshold = lambda state: percent
    if "route_evaluations" in parameters:
        budget = parameters["route_evaluations"]
        service.reoptimize_after_report = (
            (lambda *args, **kwargs: False) if budget == 0 else
            (lambda state, cid, now: policy.reoptimize_after_report(
                state, cid, now, max_evaluations=budget, wall_cutoff_seconds=0.02)))
    if "repair_evaluations" in parameters:
        budget = parameters["repair_evaluations"]
        service.repair_unheld_pair_after_report = (
            (lambda *args, **kwargs: False) if budget == 0 else
            (lambda state, cid, now: policy.repair_unheld_pair_after_report(
                state, cid, now, max_evaluations=budget, wall_cutoff_seconds=0.02)))
    if "exchange_evaluations" in parameters:
        budget = parameters["exchange_evaluations"]
        service.small_fleet_exchange = (service.choose if budget == 0 else
                                        policy.exchange_strategy(
                                            move_budget=budget,
                                            wall_cutoff_seconds=0.02))
    if "replan_seconds" in parameters:
        limit = parameters["replan_seconds"]
        original = service.replan_orders
        service.replan_orders = lambda state, order_ids, at, exclude=None: original(
            state, order_ids, at, exclude=exclude, wall_cutoff_seconds=limit)
    if "two_rest_evaluations" in parameters:
        budget = parameters["two_rest_evaluations"]
        original = service.choose_two
        service.choose_two = lambda state, oid, at, wall_cutoff_seconds=0.12: original(
            state, oid, at, max_evaluations=budget,
            wall_cutoff_seconds=min(0.12, wall_cutoff_seconds))

    def restore():
        (policy.PLANNING_WINDOW, policy.DISPATCH_WINDOW, policy.LATE_LIMIT,
         policy.HIGH_PRICE_FLOOR,
         policy.HIGH_PRICE_THRESHOLD, policy.admission_threshold,
         service.reoptimize_after_report, service.repair_unheld_pair_after_report,
         service.small_fleet_exchange, service.replan_orders, service.choose_two) = saved

    return restore


def load_rows():
    return ([json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines()
             if line] if LOG.exists() else [])


def play(case, phase, variant, floor_value):
    day = world.make_day(case["seed"], orders=case["orders"],
                         couriers=case["couriers"], stage=4)
    ceiling = sum(order["price"] for order in day["orders"])
    direct = Direct()
    restore = install(variant)
    began = time.perf_counter()
    started = datetime.now(timezone.utc).isoformat()
    try:
        played = world.World(day, direct, stage=4)
        played.play()
        world.audit(played)
        value = played.result.value
        accepted = list(played.result.orders.values())
        cancelled = [item for item in accepted if item["cancelled_at"] is not None]
        refused_price = ceiling - sum(item["price"] for item in accepted)
        cancelled_price = sum(item["price"] for item in cancelled)
        result = {"started_at_utc": started,
                  "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                  "phase": phase,
                  "family": "accepted_floor" if variant is None else variant["family"],
                  "variant_id": "floor" if variant is None else variant["id"],
                  "parameters": {} if variant is None else variant["parameters"],
                  "floor_tree_sha": FLOOR, "seed": case["seed"],
                  "orders": case["orders"], "couriers": case["couriers"],
                  "kind": case["kind"], "value": value,
                  "floor_value": value if floor_value is None else floor_value,
                  "ceiling": ceiling, "accepted": len(accepted),
                  "cancelled": len(cancelled), "refused": played.result.refused,
                  "refused_price_loss": refused_price,
                  "cancelled_price_loss": cancelled_price,
                  "live_timing_loss": ceiling - refused_price - cancelled_price - value,
                  "calls": direct.calls,
                  "slowest_in_process_seconds": round(direct.slowest, 6),
                  "elapsed_seconds": round(time.perf_counter() - began, 3),
                  "audit": "pass"}
        base = result["floor_value"]
        result["unclamped_vs_floor"] = (
            round(100 * (value - base) / (ceiling - base), 6)
            if ceiling != base else 0.0)
        return result
    finally:
        restore()


def run_schedule(phase, schedule):
    rows = load_rows()
    seen = {(row["phase"], row["variant_id"], row["seed"]) for row in rows}
    floor_values = {(row["phase"], row["seed"]): row["value"]
                    for row in rows if row["variant_id"] == "floor"}

    def record(row):
        key = (row["phase"], row["variant_id"], row["seed"])
        assert key not in seen
        with LOG.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        seen.add(key)
        if row["variant_id"] == "floor":
            floor_values[(phase, row["seed"])] = row["value"]
        if len(seen) % 10 == 0 or row["variant_id"] == "floor":
            print(json.dumps({"completed": len(seen), "phase": phase,
                              "variant": row["variant_id"], "seed": row["seed"],
                              "value": row["value"],
                              "delta": row["unclamped_vs_floor"]}), flush=True)

    # Each worker is a separate interpreter, so variant monkeypatches cannot
    # cross-contaminate another case. The parent is the sole ledger writer.
    with ProcessPoolExecutor(max_workers=4) as pool:
        controls = [(case, variant) for case, variant in schedule if variant is None and
                    (phase, "floor", case["seed"]) not in seen]
        futures = [pool.submit(play, case, phase, None, None) for case, _ in controls]
        for future in as_completed(futures):
            record(future.result())
        trials = [(case, variant) for case, variant in schedule if variant is not None and
                  (phase, variant["id"], case["seed"]) not in seen]
        futures = []
        for case, variant in trials:
            floor_value = floor_values.get((phase, case["seed"]))
            if floor_value is None:
                raise RuntimeError(f"floor control missing for seed {case['seed']}")
            futures.append(pool.submit(play, case, phase, variant, floor_value))
        for future in as_completed(futures):
            record(future.result())
    counts = {name: sum(row["phase"] == name for row in load_rows())
              for name in ("tuning", "holdout")}
    print(json.dumps({"completed": counts, "total": sum(counts.values())}), flush=True)


def select_finalists():
    if FINALISTS.exists():
        raise RuntimeError("finalists already fixed")
    rows = load_rows()
    tuning = [row for row in rows if row["phase"] == "tuning"]
    assert len(tuning) == 208 and all(row["audit"] == "pass" for row in tuning)
    seeds = {case["seed"] for case in SELECTION["tuning"]}
    ranking = []
    for variant in variants():
        scored = [row for row in tuning if row["variant_id"] == variant["id"]]
        assert len(scored) == 4 and {row["seed"] for row in scored} == seeds
        mean = sum(row["unclamped_vs_floor"] for row in scored) / 4
        ranking.append((mean, variant))
    ranking.sort(key=lambda item: (-item[0], item[1]["id"]))
    chosen, families = [], set()
    for mean, variant in ranking:
        if variant["family"] not in families:
            chosen.append({**variant, "tuning_mean_unclamped_vs_floor": round(mean, 6)})
            families.add(variant["family"])
        if len(chosen) == 3:
            break
    document = {"selected_at_utc": datetime.now(timezone.utc).isoformat(),
                "selection_rule": "Top variant in each of the three highest-ranking distinct families by four-case tuning mean; compare with floor on the untouched eight-case holdout.",
                "tuning_run_count": 208, "finalists": chosen}
    FINALISTS.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(document), flush=True)


def main():
    mode = sys.argv[2]
    if mode == "tuning":
        cases = SELECTION["tuning"]
        schedule = [(case, None) for case in cases]
        schedule += [(case, variant) for variant in variants() for case in cases]
        assert len(schedule) == 208
        run_schedule("tuning", schedule)
    elif mode == "select":
        select_finalists()
    elif mode == "holdout":
        document = json.loads(FINALISTS.read_text(encoding="utf-8"))
        assert document["tuning_run_count"] == 208 and len(document["finalists"]) == 3
        cases = SELECTION["coder_holdout"]
        schedule = [(case, None) for case in cases]
        schedule += [(case, variant) for variant in document["finalists"] for case in cases]
        assert len(schedule) == 32
        run_schedule("holdout", schedule)
        rows = load_rows()
        assert len(rows) == 240 and all(row["audit"] == "pass" for row in rows)
        assert len({(r["phase"], r["variant_id"], r["seed"]) for r in rows}) == 240
    else:
        raise ValueError(mode)


if __name__ == "__main__":
    main()
