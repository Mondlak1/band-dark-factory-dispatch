"""Route planning and the single boundary that publishes dispatches and routes."""

from collections import Counter
import time

from model import travel, value


def stop_location(state, stop):
    order = state["orders"][stop["order_id"]]
    if stop["action"] == "pickup":
        return state["restaurants"][order["restaurant_id"]]["location"]
    return order["dropoff"]


def plan_value(state, courier_id, plan, now):
    """Return value or None if a plan violates precedence, capacity or timing."""
    courier = state["couriers"][courier_id]
    pinned = courier["route"][0] if courier["route"] else None
    if pinned and (not plan or plan[0] != pinned):
        return None
    when = now
    here = courier["location"]
    onboard = {oid for oid in courier["order_ids"]
               if state["orders"][oid]["status"] == "picked_up"}
    held_slots = set(courier["order_ids"])
    total = 0
    picked = set(onboard)
    dropped = set()
    for index, stop in enumerate(plan):
        oid = stop["order_id"]
        order = state["orders"][oid]
        if oid in dropped:
            return None
        destination = stop_location(state, stop)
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
            if oid not in held_slots:
                if len(held_slots) >= courier["capacity"]:
                    return None
                held_slots.add(oid)
            when = max(arrival, order["ready_at"])
            onboard.add(oid)
            picked.add(oid)
            if len(onboard) > courier["capacity"]:
                return None
        else:
            if oid not in onboard:
                return None
            when = arrival
            if when > order["promised_by"] + 1800:
                return None
            total += value(order, when)
            onboard.remove(oid)
            dropped.add(oid)
            held_slots.remove(oid)
        here = destination
    return total if not onboard and picked == dropped else None


def choose(state, order_id, at, max_evaluations=3000, wall_cutoff_seconds=0.12):
    """Find the greatest safe marginal-value pair insertion in all courier plans."""
    deadline = time.perf_counter() + wall_cutoff_seconds
    price = state["orders"][order_id]["price"]
    pickup = {"order_id": order_id, "action": "pickup"}
    dropoff = {"order_id": order_id, "action": "dropoff"}
    best = None
    attempts = 0
    for cid in sorted(state["couriers"]):
        if time.perf_counter() >= deadline:
            break
        plan = state["queues"][cid]
        old_value = plan_value(state, cid, plan, at)
        if old_value is None:
            continue
        first = 1 if state["couriers"][cid]["route"] else 0
        for pickup_pos in range(first, len(plan) + 1):
            for dropoff_pos in range(pickup_pos + 1, len(plan) + 2):
                if attempts >= max_evaluations or time.perf_counter() >= deadline:
                    return None if best is None else best[1:]
                attempts += 1
                candidate = plan[:pickup_pos] + [pickup] + plan[pickup_pos:]
                candidate = candidate[:dropoff_pos] + [dropoff] + candidate[dropoff_pos:]
                worth = plan_value(state, cid, candidate, at)
                if worth is None:
                    continue
                gain = worth - old_value
                if gain * 4 < price * 3:
                    continue
                key = (-gain, cid, pickup_pos, dropoff_pos)
                if best is None or key < best[0]:
                    best = (key, cid, pickup_pos, dropoff_pos)
    return None if best is None else best[1:]


def _expected_stops(state, courier):
    expected = []
    for oid in courier["order_ids"]:
        status = state["orders"][oid]["status"]
        if status == "dispatched":
            expected.append((oid, "pickup"))
            expected.append((oid, "dropoff"))
        elif status == "picked_up":
            expected.append((oid, "dropoff"))
        else:
            raise AssertionError("held order is not active")
    return Counter(expected)


def _force_overdue(state, at, dispatched):
    """Fill available slots before a response could expose an idle overdue order."""
    overdue = sorted((order for order in state["orders"].values()
                      if order["status"] == "placed" and order["promised_by"] < at),
                     key=lambda order: (order["promised_by"], order["order_id"]))
    for order in overdue:
        available = [cid for cid, courier in state["couriers"].items()
                     if len(courier["order_ids"]) < courier["capacity"]]
        if not available:
            break
        oid = order["order_id"]
        cid = min(available)
        for plan in state["queues"].values():
            plan[:] = [stop for stop in plan if stop["order_id"] != oid]
        state["queues"][cid].extend(({"order_id": oid, "action": "pickup"},
                                      {"order_id": oid, "action": "dropoff"}))
        order.update(status="dispatched", courier_id=cid, dispatched_at=at)
        state["couriers"][cid]["order_ids"].append(oid)
        dispatched.append({"courier_id": cid, "order_id": oid})


def publish(state, at, reporting_cid=None):
    """Make assignments visible once, then validate every exposed route."""
    old_routes = {cid: list(courier["route"])
                  for cid, courier in state["couriers"].items()}
    dispatched = []
    _force_overdue(state, at, dispatched)
    for cid in sorted(state["couriers"]):
        courier = state["couriers"][cid]
        for stop in state["queues"][cid]:
            if len(courier["order_ids"]) >= courier["capacity"]:
                break
            if stop["action"] != "pickup":
                continue
            oid = stop["order_id"]
            order = state["orders"][oid]
            if order["status"] != "placed":
                continue
            order.update(status="dispatched", courier_id=cid, dispatched_at=at)
            courier["order_ids"].append(oid)
            dispatched.append({"courier_id": cid, "order_id": oid})
    routes = []
    for cid in sorted(state["couriers"]):
        courier = state["couriers"][cid]
        held = set(courier["order_ids"])
        new_route = [dict(stop) for stop in state["queues"][cid]
                     if stop["order_id"] in held]
        actual = Counter((stop["order_id"], stop["action"]) for stop in new_route)
        if actual != _expected_stops(state, courier):
            raise AssertionError("route does not match held orders")
        if len(held) != len(courier["order_ids"]) or len(held) > courier["capacity"]:
            raise AssertionError("courier capacity or order uniqueness violated")
        before = old_routes[cid]
        if before and cid != reporting_cid and new_route[:1] != before[:1]:
            raise AssertionError("on-the-way courier's next stop changed")
        courier["route"] = new_route
        courier["order_id"] = new_route[0]["order_id"] if new_route else None
        courier["status"] = ("idle" if not new_route else
                             "to_pickup" if new_route[0]["action"] == "pickup"
                             else "to_dropoff")
        if cid == reporting_cid or not before and new_route:
            state["departed_at"][cid] = at if new_route else None
        elif not new_route:
            state["departed_at"][cid] = None
        if new_route != before or cid == reporting_cid:
            routes.append({"courier_id": cid, "stops": new_route})
    return dispatched, routes
