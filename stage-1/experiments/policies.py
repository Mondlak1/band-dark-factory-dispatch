"""Experimental decision families. None is loaded by the production server."""

import time

from model import travel, value
from policy import _free


def queue_value(state, courier_id, queue, at, late_limit=1800):
    when, here = _free(state, courier_id, at)
    total = 0
    for order_id in queue:
        order = state["orders"][order_id]
        restaurant = state["restaurants"][order["restaurant_id"]]["location"]
        if when > order["promised_by"]:
            return None
        when = max(when + travel(here, restaurant), order["ready_at"])
        when += travel(restaurant, order["dropoff"])
        if when > order["promised_by"] + late_limit:
            return None
        total += value(order, when)
        here = order["dropoff"]
    return total


def best_insertion(state, order_id, at, fraction, late_limit, deadline,
                   courier_ids=None):
    numerator, denominator = fraction
    best = None
    price = state["orders"][order_id]["price"]
    for courier_id in courier_ids or sorted(state["couriers"]):
        if time.perf_counter() >= deadline:
            break
        queue = state["queues"][courier_id]
        current = queue_value(state, courier_id, queue, at, late_limit)
        if current is None:
            continue
        for position in range(len(queue) + 1):
            candidate = queue[:position] + [order_id] + queue[position:]
            worth = queue_value(state, courier_id, candidate, at, late_limit)
            if worth is None:
                continue
            gain = worth - current
            if gain * denominator < price * numerator:
                continue
            key = (-gain, courier_id, position)
            if best is None or key < best[0]:
                best = (key, courier_id, position, gain)
    return best


def threshold(fraction=(3, 4), late_limit=1800, budget_seconds=0.06):
    """Baseline family: fixed marginal-value threshold and queue horizon."""
    def choose(state, order_id, at):
        deadline = time.perf_counter() + budget_seconds
        best = best_insertion(state, order_id, at, fraction, late_limit, deadline)
        return None if best is None else (best[1], best[2])
    return choose


def immediate(fraction=(0, 1), priority="value", budget_seconds=0.06):
    """Dispatch-now family: no future reservations; compare idle couriers only."""
    numerator, denominator = fraction

    def choose(state, order_id, at):
        order = state["orders"][order_id]
        restaurant = state["restaurants"][order["restaurant_id"]]["location"]
        best = None
        deadline = time.perf_counter() + budget_seconds
        for courier_id in sorted(state["couriers"]):
            if time.perf_counter() >= deadline:
                break
            courier = state["couriers"][courier_id]
            if courier["status"] != "idle":
                continue
            pickup = max(at + travel(courier["location"], restaurant), order["ready_at"])
            delivered = pickup + travel(restaurant, order["dropoff"])
            if at > order["promised_by"] or delivered > order["promised_by"] + 1800:
                continue
            worth = value(order, delivered)
            if worth * denominator < order["price"] * numerator:
                continue
            metric = (-worth, delivered) if priority == "value" else (delivered, -worth)
            key = (*metric, courier_id)
            if best is None or key < best[0]:
                best = (key, courier_id)
        return None if best is None else (best[1], 0)
    return choose


def swap(fraction=(1, 2), shortlist=8, budget_seconds=0.08):
    """Exchange family: migrate one waiting order before inserting the new one."""
    numerator, denominator = fraction

    def choose(state, order_id, at):
        deadline = time.perf_counter() + budget_seconds
        baseline = best_insertion(state, order_id, at, fraction, 1800, deadline)
        best_gain = baseline[3] if baseline else -1
        best_swap = None
        restaurant = state["restaurants"][state["orders"][order_id]["restaurant_id"]]["location"]
        near = sorted(state["couriers"], key=lambda cid: (
            _free(state, cid, at)[0] + travel(_free(state, cid, at)[1], restaurant), cid))[:shortlist]
        for source in near:
            if time.perf_counter() >= deadline:
                break
            original = state["queues"][source]
            if not original:
                continue
            source_worth = queue_value(state, source, original, at)
            if source_worth is None:
                continue
            for old_id in original:
                if time.perf_counter() >= deadline:
                    break
                without = [oid for oid in original if oid != old_id]
                for new_pos in range(len(without) + 1):
                    new_queue = without[:new_pos] + [order_id] + without[new_pos:]
                    new_worth = queue_value(state, source, new_queue, at)
                    if new_worth is None:
                        continue
                    for target in sorted(state["couriers"]):
                        if time.perf_counter() >= deadline:
                            break
                        if target == source:
                            continue
                        target_queue = state["queues"][target]
                        target_worth = queue_value(state, target, target_queue, at)
                        if target_worth is None:
                            continue
                        for old_pos in range(len(target_queue) + 1):
                            moved = target_queue[:old_pos] + [old_id] + target_queue[old_pos:]
                            moved_worth = queue_value(state, target, moved, at)
                            if moved_worth is None:
                                continue
                            gain = new_worth + moved_worth - source_worth - target_worth
                            if gain * denominator < state["orders"][order_id]["price"] * numerator:
                                continue
                            key = (-gain, source, new_pos, target, old_pos)
                            if gain > best_gain or (gain == best_gain and best_swap and key < best_swap[0]):
                                best_gain = gain
                                best_swap = (key, source, new_pos, target, old_pos, old_id)
        if best_swap is None:
            return None if baseline is None else (baseline[1], baseline[2])
        _, source, new_pos, target, old_pos, old_id = best_swap
        state["queues"][source].remove(old_id)
        state["queues"][target].insert(old_pos, old_id)
        return source, new_pos

    return choose
