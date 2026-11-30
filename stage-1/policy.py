"""Queue insertion policy. All estimates use the same integer travel arithmetic as the API."""

import time

from model import travel, value


def _free(state, courier_id, now):
    courier = state["couriers"][courier_id]
    if courier["status"] == "idle":
        return now, courier["location"]
    current = state["orders"][courier["order_id"]]
    restaurant = state["restaurants"][current["restaurant_id"]]["location"]
    if courier["status"] == "to_pickup":
        pickup = max(current["dispatched_at"] + travel(courier["location"], restaurant),
                     current["ready_at"])
    else:
        pickup = current["picked_up_at"]
    return max(now, pickup + travel(restaurant, current["dropoff"])), current["dropoff"]


def queue_value(state, courier_id, queue, now):
    when, here = _free(state, courier_id, now)
    total = 0
    for order_id in queue:
        order = state["orders"][order_id]
        restaurant = state["restaurants"][order["restaurant_id"]]["location"]
        if when > order["promised_by"]:
            return None
        when = max(when + travel(here, restaurant), order["ready_at"])
        when += travel(restaurant, order["dropoff"])
        if when > order["promised_by"] + 1800:
            return None
        total += value(order, when)
        here = order["dropoff"]
    return total


def choose(state, order_id, at):
    """Return the greatest marginal-value insertion, breaking ties by id and position."""
    best = None
    price = state["orders"][order_id]["price"]
    for courier_id in sorted(state["couriers"]):
        queue = state["queues"][courier_id]
        current = queue_value(state, courier_id, queue, at)
        if current is None:
            continue
        for position in range(len(queue) + 1):
            candidate = queue[:position] + [order_id] + queue[position:]
            worth = queue_value(state, courier_id, candidate, at)
            if worth is None:
                continue
            gain = worth - current
            if gain * 4 < price * 3:
                continue
            key = (-gain, courier_id, position)
            if best is None or key < best[0]:
                best = (key, courier_id, position)
    return None if best is None else (best[1], best[2])


def _bounded_insertion(state, order_id, at, deadline, max_insertions=2000):
    """The starting policy's best insertion, with count and time cutoffs."""
    best = None
    attempts = 0
    price = state["orders"][order_id]["price"]
    for courier_id in sorted(state["couriers"]):
        if time.perf_counter() >= deadline:
            break
        queue = state["queues"][courier_id]
        current = queue_value(state, courier_id, queue, at)
        if current is None:
            continue
        for position in range(len(queue) + 1):
            if attempts >= max_insertions or time.perf_counter() >= deadline:
                return best
            attempts += 1
            candidate = queue[:position] + [order_id] + queue[position:]
            worth = queue_value(state, courier_id, candidate, at)
            if worth is None:
                continue
            gain = worth - current
            if gain * 4 < price * 3:
                continue
            key = (-gain, courier_id, position)
            if best is None or key < best[0]:
                best = (key, courier_id, position, gain)
    return best


def exchange_choose(state, order_id, at, max_moves=128, target_near=True,
                    wall_cutoff_seconds=0.1):
    """Move one waiting order to another queue if it improves the new insertion.

    A fixed number of evaluated moves normally stops the search. The wall-clock
    cutoff is a safety limit and returns the best safe plan found so far.
    Only not-yet-dispatched orders occur in queues, so an exchange changes no
    published courier or order assignment.
    """
    deadline = time.perf_counter() + wall_cutoff_seconds
    baseline = _bounded_insertion(state, order_id, at, deadline)
    best_gain = baseline[3] if baseline else -1
    best_swap = None
    restaurant = state["restaurants"][state["orders"][order_id]["restaurant_id"]]["location"]
    free = {cid: _free(state, cid, at) for cid in state["couriers"]}
    near = sorted(free, key=lambda cid: (
        free[cid][0] + travel(free[cid][1], restaurant), cid))[:8]
    attempts = 0
    for source in near:
        if attempts >= max_moves or time.perf_counter() >= deadline:
            break
        original = state["queues"][source]
        if not original:
            continue
        source_worth = queue_value(state, source, original, at)
        if source_worth is None:
            continue
        for old_id in original:
            if attempts >= max_moves or time.perf_counter() >= deadline:
                break
            without = [oid for oid in original if oid != old_id]
            old_order = state["orders"][old_id]
            old_restaurant = state["restaurants"][old_order["restaurant_id"]]["location"]
            targets = (sorted(free, key=lambda cid: (
                free[cid][0] + travel(free[cid][1], old_restaurant), cid))
                       if target_near else sorted(free))
            for new_pos in range(len(without) + 1):
                new_queue = without[:new_pos] + [order_id] + without[new_pos:]
                new_worth = queue_value(state, source, new_queue, at)
                if new_worth is None:
                    continue
                for target in targets:
                    if attempts >= max_moves or time.perf_counter() >= deadline:
                        break
                    if target == source:
                        continue
                    target_queue = state["queues"][target]
                    target_worth = queue_value(state, target, target_queue, at)
                    if target_worth is None:
                        continue
                    for old_pos in range(len(target_queue) + 1):
                        if attempts >= max_moves or time.perf_counter() >= deadline:
                            break
                        attempts += 1
                        moved = target_queue[:old_pos] + [old_id] + target_queue[old_pos:]
                        moved_worth = queue_value(state, target, moved, at)
                        if moved_worth is None:
                            continue
                        gain = new_worth + moved_worth - source_worth - target_worth
                        if gain * 4 < state["orders"][order_id]["price"] * 3:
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


def dispatch(state, at):
    """Publish all possible assignments, including overdue waiting orders first."""
    result = []
    idle = sorted(cid for cid, c in state["couriers"].items() if c["status"] == "idle")
    overdue = sorted((o for o in state["orders"].values()
                      if o["status"] == "placed" and o["promised_by"] < at),
                     key=lambda o: (o["promised_by"], o["order_id"]))
    for cid in idle:
        queue = state["queues"][cid]
        if overdue:
            order = overdue.pop(0)
            assigned = order["order_id"]
            for other in state["queues"].values():
                if assigned in other:
                    other.remove(assigned)
        elif queue:
            assigned = queue.pop(0)
            order = state["orders"][assigned]
        else:
            continue
        if order["status"] != "placed":
            continue
        order.update(status="dispatched", courier_id=cid, dispatched_at=at)
        state["couriers"][cid].update(status="to_pickup", order_id=assigned)
        result.append({"courier_id": cid, "order_id": assigned})
    return result
