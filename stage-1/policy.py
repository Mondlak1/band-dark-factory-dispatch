"""Queue insertion policy. All estimates use the same integer travel arithmetic as the API."""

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
