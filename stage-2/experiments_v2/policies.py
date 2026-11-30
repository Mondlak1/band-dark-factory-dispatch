"""In-process Stage 2 strategy families; production policy stays untouched."""

import time

from model import travel, value
import policy


def plan_value_limit(state, courier_id, plan, now, late_limit):
    """The starting plan evaluator with a swept feasibility horizon."""
    if late_limit == 1800:
        return policy.plan_value(state, courier_id, plan, now)
    courier = state["couriers"][courier_id]
    pinned = courier["route"][0] if courier["route"] else None
    if pinned and (not plan or plan[0] != pinned):
        return None
    when = now
    here = courier["location"]
    onboard = {oid for oid in courier["order_ids"]
               if state["orders"][oid]["status"] == "picked_up"}
    held = set(courier["order_ids"])
    picked = set(onboard)
    dropped = set()
    total = 0
    for index, stop in enumerate(plan):
        oid = stop["order_id"]
        order = state["orders"][oid]
        if oid in dropped:
            return None
        destination = policy.stop_location(state, stop)
        departure = when
        if index == 0 and pinned:
            departure = state["departed_at"].get(courier_id)
            if departure is None:
                departure = now
            arrival = max(now, departure + travel(here, destination))
        else:
            arrival = when + travel(here, destination)
        if stop["action"] == "pickup":
            if oid in picked or departure > order["promised_by"]:
                return None
            if oid not in held:
                if len(held) >= courier["capacity"]:
                    return None
                held.add(oid)
            when = max(arrival, order["ready_at"])
            onboard.add(oid)
            picked.add(oid)
            if len(onboard) > courier["capacity"]:
                return None
        else:
            if oid not in onboard:
                return None
            when = arrival
            if when > order["promised_by"] + late_limit:
                return None
            total += value(order, when)
            onboard.remove(oid)
            dropped.add(oid)
            held.remove(oid)
        here = destination
    return total if not onboard and picked == dropped else None


def insertion(threshold_percent=75, late_limit=1800, mode="interleaved",
              max_evaluations=5000, wall_cutoff_seconds=0.12):
    """Return a deterministic stop-pair chooser with a wall safety cutoff."""
    def choose(state, order_id, at):
        deadline = time.perf_counter() + wall_cutoff_seconds
        price = state["orders"][order_id]["price"]
        pickup = {"order_id": order_id, "action": "pickup"}
        dropoff = {"order_id": order_id, "action": "dropoff"}
        best = None
        attempts = 0
        for cid in sorted(state["couriers"]):
            if time.perf_counter() >= deadline:
                break
            courier = state["couriers"][cid]
            plan = state["queues"][cid]
            old_value = plan_value_limit(state, cid, plan, at, late_limit)
            if old_value is None:
                continue
            if mode == "immediate":
                held = set(courier["order_ids"])
                if (len(held) >= courier["capacity"] or
                        any(stop["order_id"] not in held for stop in plan)):
                    continue
                positions = ((len(plan), len(plan) + 1),)
            else:
                first = 1 if courier["route"] else 0
                positions = ((p, d) for p in range(first, len(plan) + 1)
                             for d in range(p + 1, len(plan) + 2))
            for pickup_pos, dropoff_pos in positions:
                if attempts >= max_evaluations or time.perf_counter() >= deadline:
                    return None if best is None else best[1:]
                attempts += 1
                candidate = plan[:pickup_pos] + [pickup] + plan[pickup_pos:]
                candidate = candidate[:dropoff_pos] + [dropoff] + candidate[dropoff_pos:]
                worth = plan_value_limit(state, cid, candidate, at, late_limit)
                if worth is None:
                    continue
                gain = worth - old_value
                if gain * 100 < price * threshold_percent:
                    continue
                key = (-gain, cid, pickup_pos, dropoff_pos)
                if best is None or key < best[0]:
                    best = (key, cid, pickup_pos, dropoff_pos)
        return None if best is None else best[1:]
    return choose


def reorder(move_budget=32, wall_cutoff_seconds=0.012):
    """After greedy insertion, improve one other courier's planned stop order."""
    def choose(state, order_id, at):
        choice = policy.choose(state, order_id, at)
        if choice is None:
            return None
        deadline = time.perf_counter() + wall_cutoff_seconds
        best_gain = 0
        best = None
        visits = 0
        couriers = sorted(state["couriers"],
                          key=lambda cid: (-sum(state["orders"][stop["order_id"]]["status"] == "placed"
                                                for stop in state["queues"][cid]), cid))
        for cid in couriers:
            if cid == choice[0]:
                continue
            plan = state["queues"][cid]
            old_value = policy.plan_value(state, cid, plan, at)
            if old_value is None:
                continue
            planned = sorted({stop["order_id"] for stop in plan
                              if state["orders"][stop["order_id"]]["status"] == "placed"})
            for oid in planned:
                base = [stop for stop in plan if stop["order_id"] != oid]
                first = 1 if state["couriers"][cid]["route"] else 0
                pickup = {"order_id": oid, "action": "pickup"}
                dropoff = {"order_id": oid, "action": "dropoff"}
                for p in range(first, len(base) + 1):
                    for d in range(p + 1, len(base) + 2):
                        if visits >= move_budget or time.perf_counter() >= deadline:
                            if best is not None:
                                state["queues"][best[0]] = best[1]
                            return choice
                        visits += 1
                        candidate = base[:p] + [pickup] + base[p:]
                        candidate = candidate[:d] + [dropoff] + candidate[d:]
                        worth = policy.plan_value(state, cid, candidate, at)
                        if worth is not None and worth - old_value > best_gain:
                            best_gain = worth - old_value
                            best = (cid, candidate)
        if best is not None:
            state["queues"][best[0]] = best[1]
        return choice
    return choose


def exchange(move_budget=64, wall_cutoff_seconds=0.02):
    """Stage-1 exchange carried into stop-pair plans for unheld orders only.

    A deterministic evaluated-move count is the normal bound. The clock is an
    additional safety cutoff. The best valid insertion is always the fallback.
    """
    def choose(state, order_id, at):
        baseline = policy.choose(state, order_id, at)
        deadline = time.perf_counter() + wall_cutoff_seconds
        pickup = {"order_id": order_id, "action": "pickup"}
        dropoff = {"order_id": order_id, "action": "dropoff"}
        price = state["orders"][order_id]["price"]
        best_gain = -1
        if baseline is not None:
            cid, p, d = baseline
            original = state["queues"][cid]
            candidate = original[:p] + [pickup] + original[p:]
            candidate = candidate[:d] + [dropoff] + candidate[d:]
            original_value = policy.plan_value(state, cid, original, at)
            candidate_value = policy.plan_value(state, cid, candidate, at)
            if original_value is not None and candidate_value is not None:
                best_gain = candidate_value - original_value

        new_restaurant = state["restaurants"][state["orders"][order_id]["restaurant_id"]]["location"]
        source_ids = sorted(state["couriers"],
                            key=lambda cid: (travel(state["couriers"][cid]["location"], new_restaurant), cid))[:8]
        best = None
        attempts = 0
        for source in source_ids:
            if time.perf_counter() >= deadline:
                break
            source_plan = state["queues"][source]
            source_value = policy.plan_value(state, source, source_plan, at)
            if source_value is None:
                continue
            movable = sorted({stop["order_id"] for stop in source_plan
                              if state["orders"][stop["order_id"]]["status"] == "placed"})
            for old_id in movable:
                old_pickup = {"order_id": old_id, "action": "pickup"}
                old_dropoff = {"order_id": old_id, "action": "dropoff"}
                base = [stop for stop in source_plan if stop["order_id"] != old_id]
                first_source = 1 if state["couriers"][source]["route"] else 0
                old_restaurant = state["restaurants"][state["orders"][old_id]["restaurant_id"]]["location"]
                targets = sorted(state["couriers"],
                                 key=lambda cid: (travel(state["couriers"][cid]["location"], old_restaurant), cid))[:16]
                for p in range(first_source, len(base) + 1):
                    for d in range(p + 1, len(base) + 2):
                        if time.perf_counter() >= deadline:
                            break
                        inserted = base[:p] + [pickup] + base[p:]
                        inserted = inserted[:d] + [dropoff] + inserted[d:]
                        source_new_value = policy.plan_value(state, source, inserted, at)
                        if source_new_value is None:
                            continue
                        for target in targets:
                            if target == source:
                                continue
                            if attempts >= move_budget or time.perf_counter() >= deadline:
                                break
                            target_plan = state["queues"][target]
                            target_value = policy.plan_value(state, target, target_plan, at)
                            if target_value is None:
                                continue
                            first_target = 1 if state["couriers"][target]["route"] else 0
                            for tp in range(first_target, len(target_plan) + 1):
                                for td in range(tp + 1, len(target_plan) + 2):
                                    if attempts >= move_budget or time.perf_counter() >= deadline:
                                        break
                                    attempts += 1
                                    moved = target_plan[:tp] + [old_pickup] + target_plan[tp:]
                                    moved = moved[:td] + [old_dropoff] + moved[td:]
                                    moved_value = policy.plan_value(state, target, moved, at)
                                    if moved_value is None:
                                        continue
                                    gain = source_new_value + moved_value - source_value - target_value
                                    if gain * 4 < price * 3 or gain <= best_gain:
                                        continue
                                    best_gain = gain
                                    best = (source, p, d, base, target, moved)
                                if attempts >= move_budget or time.perf_counter() >= deadline:
                                    break
                            if attempts >= move_budget or time.perf_counter() >= deadline:
                                break
                        if attempts >= move_budget or time.perf_counter() >= deadline:
                            break
                    if attempts >= move_budget or time.perf_counter() >= deadline:
                        break
                if attempts >= move_budget or time.perf_counter() >= deadline:
                    break
            if attempts >= move_budget or time.perf_counter() >= deadline:
                break
        if best is not None:
            source, p, d, base, target, moved = best
            state["queues"][source] = base
            state["queues"][target] = moved
            return source, p, d
        return baseline
    return choose
