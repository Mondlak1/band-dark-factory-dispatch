"""Route planning and the single boundary that publishes dispatches and routes."""

from collections import Counter
import time

from model import blocks, on_shift, travel, value


PLANNING_WINDOW = 900
DISPATCH_WINDOW = 1800
LATE_LIMIT = 1800
HIGH_PRICE_FLOOR = 12500
HIGH_PRICE_THRESHOLD = 85


def stop_location(state, stop):
    order = state["orders"][stop["order_id"]]
    if stop["action"] == "pickup":
        return state["restaurants"][order["restaurant_id"]]["location"]
    if stop["action"] == "second_pickup":
        return state["restaurants"][order["second_restaurant_id"]]["location"]
    return order["dropoff"]


def pickup_actions(order):
    return ("pickup", "second_pickup") if order["second_restaurant_id"] else ("pickup",)


def order_stops(order_id, order, first="pickup"):
    pickups = pickup_actions(order)
    if len(pickups) == 2 and first == "second_pickup":
        pickups = pickups[::-1]
    return [{"order_id": order_id, "action": action}
            for action in (*pickups, "dropoff")]


def plan_value(state, courier_id, plan, now, allow_held_late=False,
               allow_first_reorder=False, target_order_id=None):
    """Return value or None if a plan violates precedence, capacity or timing."""
    courier = state["couriers"][courier_id]
    pinned = courier["route"][0] if courier["route"] and not allow_first_reorder else None
    if pinned and (not plan or plan[0] != pinned):
        return None
    shift = courier["shift"]
    when = max(now, shift["start"]) if shift and not pinned else now
    here = courier["location"]
    onboard = {oid for oid in courier["order_ids"]
               if state["orders"][oid]["picked_up_at"] is not None or
               state["orders"][oid]["second_picked_up_at"] is not None}
    held_slots = set(courier["order_ids"])
    total = 0
    target_delivery_at = None
    picked = {(oid, action) for oid in courier["order_ids"]
              for action, field in (("pickup", "picked_up_at"),
                                    ("second_pickup", "second_picked_up_at"))
              if state["orders"][oid][field] is not None}
    dropped = set()
    for index, stop in enumerate(plan):
        oid = stop["order_id"]
        order = state["orders"][oid]
        if oid in dropped:
            return None
        destination = stop_location(state, stop)
        departure = when
        action = stop["action"]
        if action in ("pickup", "second_pickup") and oid not in held_slots:
            ready = order["ready_at"] if action == "pickup" else order["second_ready_at"]
            departure = max(departure, ready - PLANNING_WINDOW)
        if index == 0 and pinned:
            departure = state["departed_at"].get(courier_id)
            if departure is None:
                departure = now
            arrival = max(now, departure + travel(here, destination, departure, state["traffic"]))
        else:
            arrival = departure + travel(here, destination, departure, state["traffic"])
        if action in ("pickup", "second_pickup"):
            if action not in pickup_actions(order) or (oid, action) in picked or (
                    departure > order["promised_by"] and
                                 (not allow_held_late or order["status"] == "placed")):
                return None
            if oid not in held_slots:
                if shift and departure >= shift["end"]:
                    return None
                if len(held_slots) >= courier["capacity"]:
                    return None
                held_slots.add(oid)
            ready = order["ready_at"] if action == "pickup" else order["second_ready_at"]
            when = max(arrival, ready)
            onboard.add(oid)
            picked.add((oid, action))
            if len(onboard) > courier["capacity"]:
                return None
        else:
            if oid not in onboard or any((oid, pickup) not in picked
                                         for pickup in pickup_actions(order)):
                return None
            when = arrival
            if when > order["promised_by"] + LATE_LIMIT and (not allow_held_late or
                                                        order["status"] == "placed"):
                return None
            total += value(order, when)
            if oid == target_order_id:
                target_delivery_at = when
            onboard.remove(oid)
            dropped.add(oid)
            held_slots.remove(oid)
        here = destination
    if onboard or any(oid not in dropped for oid, _ in picked):
        return None
    if target_order_id is not None:
        return total, target_delivery_at
    return total


def reoptimize_after_report(state, courier_id, now, max_evaluations=32,
                            wall_cutoff_seconds=0.02):
    """Improve held stops while the reporting courier is paused at a stop."""
    courier = state["couriers"][courier_id]
    route_length = len(courier["route"])
    if route_length < 2:
        return False
    queue = state["queues"][courier_id]
    best = [dict(stop) for stop in queue[:route_length]]
    best_value = plan_value(state, courier_id, best, now,
                            allow_held_late=True, allow_first_reorder=True)
    if best_value is None:
        return False
    deadline = time.perf_counter() + wall_cutoff_seconds
    attempts = 0
    while attempts < max_evaluations and time.perf_counter() < deadline:
        improved = False
        for index in range(route_length - 1):
            if attempts >= max_evaluations or time.perf_counter() >= deadline:
                break
            attempts += 1
            candidate = list(best)
            candidate[index], candidate[index + 1] = candidate[index + 1], candidate[index]
            candidate_value = plan_value(state, courier_id, candidate, now,
                                         allow_held_late=True, allow_first_reorder=True)
            if candidate_value is not None and candidate_value > best_value:
                best, best_value = candidate, candidate_value
                improved = True
        if not improved:
            break
    if best == queue[:route_length]:
        return False
    queue[:route_length] = best
    return True


def repair_unheld_pair_after_report(state, courier_id, now,
                                    max_evaluations=64, wall_cutoff_seconds=0.02):
    """Reinsert one planned pair to recover a feasible plan after a report."""
    queue = state["queues"][courier_id]
    if plan_value(state, courier_id, queue, now, allow_held_late=True) is not None:
        return False
    deadline = time.perf_counter() + wall_cutoff_seconds
    attempts = 0
    planned = sorted({stop["order_id"] for stop in queue
                      if state["orders"][stop["order_id"]]["status"] == "placed"},
                     key=lambda oid: (state["orders"][oid]["promised_by"], oid))
    best = None
    for oid in planned:
        if time.perf_counter() >= deadline:
            break
        base = [stop for stop in queue if stop["order_id"] != oid]
        stops = order_stops(oid, state["orders"][oid])
        first = 1 if state["couriers"][courier_id]["route"] else 0
        for p in range(first, len(base) + 1):
            for d in range(p + len(stops) - 1, len(base) + len(stops)):
                if attempts >= max_evaluations or time.perf_counter() >= deadline:
                    break
                attempts += 1
                candidate = base[:p] + stops[:-1] + base[p:]
                candidate = candidate[:d] + [stops[-1]] + candidate[d:]
                if candidate == queue:
                    continue
                evaluated = plan_value(state, courier_id, candidate, now,
                                       allow_held_late=True)
                if evaluated is None:
                    continue
                key = (-evaluated, p, d, oid)
                if best is None or key < best[0]:
                    best = (key, candidate)
            if attempts >= max_evaluations or time.perf_counter() >= deadline:
                break
    if best is None:
        return False
    state["queues"][courier_id] = best[1]
    return True


def admission_threshold(state):
    """Require more marginal value when a courier is costly to occupy."""
    count = len(state["couriers"])
    if count <= 7:
        return 75
    if count <= 12:
        return 95
    if count <= 30:
        return 75
    if count <= 50:
        return 90
    if count <= 80:
        return 85
    if count < 160:
        shifted = sum(courier["shift"] is not None for courier in state["couriers"].values())
        return 100 if shifted * 20 >= count * 13 else 95
    return 95


def choose(state, order_id, at, max_evaluations=5000, wall_cutoff_seconds=0.12,
           threshold_percent=None):
    """Find the best safe marginal-value pair insertion before either hard cutoff."""
    deadline = time.perf_counter() + wall_cutoff_seconds
    order = state["orders"][order_id]
    price = order["price"]
    threshold = admission_threshold(state) if threshold_percent is None else threshold_percent
    if len(state["couriers"]) >= 60 and at >= 40000:
        threshold = 75
    if price >= HIGH_PRICE_FLOOR:
        threshold = min(threshold, HIGH_PRICE_THRESHOLD)
    restaurant = state["restaurants"][order["restaurant_id"]]["location"]
    pickup = {"order_id": order_id, "action": "pickup"}
    dropoff = {"order_id": order_id, "action": "dropoff"}
    best = None
    attempts = 0
    eta_first = 80 <= len(state["couriers"]) < 160
    for cid in sorted(state["couriers"]):
        if time.perf_counter() >= deadline:
            break
        if state["couriers"][cid]["offline"]:
            continue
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
                evaluated = plan_value(state, cid, candidate, at, target_order_id=order_id)
                if evaluated is None:
                    continue
                worth, target_delivery_at = evaluated
                gain = worth - old_value
                if gain * 100 < price * threshold:
                    continue
                previous = (state["couriers"][cid]["location"] if pickup_pos == 0
                            else stop_location(state, plan[pickup_pos - 1]))
                approach = blocks(previous, restaurant)
                if eta_first:
                    tie = (target_delivery_at, len(plan), approach)
                elif len(state["couriers"]) < 80:
                    tie = (len(plan), approach)
                else:
                    tie = (len(plan), target_delivery_at, approach)
                key = (-gain, *tie, cid, pickup_pos, dropoff_pos)
                if best is None or key < best[0]:
                    best = (key, cid, pickup_pos, dropoff_pos)
    return None if best is None else best[1:]


def choose_two(state, order_id, at, max_evaluations=5000, wall_cutoff_seconds=0.12):
    """Bounded insertion of adjacent pickups, in either restaurant order."""
    deadline = time.perf_counter() + wall_cutoff_seconds
    order = state["orders"][order_id]
    threshold = admission_threshold(state)
    if len(state["couriers"]) >= 60 and at >= 40000:
        threshold = 75
    if order["price"] >= HIGH_PRICE_FLOOR:
        threshold = min(threshold, HIGH_PRICE_THRESHOLD)
    best = None
    attempts = 0
    for cid in sorted(state["couriers"]):
        if time.perf_counter() >= deadline:
            break
        if state["couriers"][cid]["offline"]:
            continue
        plan = state["queues"][cid]
        old = plan_value(state, cid, plan, at)
        if old is None:
            continue
        first = 1 if state["couriers"][cid]["route"] else 0
        for p in range(first, len(plan) + 1):
            for d in range(p + 2, len(plan) + 3):
                for orientation in ("pickup", "second_pickup"):
                    if attempts >= max_evaluations or time.perf_counter() >= deadline:
                        return None if best is None else best[1:]
                    attempts += 1
                    stops = order_stops(order_id, order, orientation)
                    candidate = plan[:p] + stops[:2] + plan[p:]
                    candidate = candidate[:d] + [stops[2]] + candidate[d:]
                    worth = plan_value(state, cid, candidate, at)
                    if worth is None:
                        continue
                    gain = worth - old
                    if gain * 100 < order["price"] * threshold:
                        continue
                    tie = (-gain, len(plan), cid, p, d, orientation)
                    if best is None or tie < best[0]:
                        best = (tie, cid, candidate)
    return None if best is None else best[1:]


def _expected_stops(state, courier):
    expected = []
    for oid in courier["order_ids"]:
        order = state["orders"][oid]
        if order["status"] not in ("dispatched", "picked_up"):
            raise AssertionError("held order is not active")
        if order["picked_up_at"] is None:
            expected.append((oid, "pickup"))
        if order["second_restaurant_id"] and order["second_picked_up_at"] is None:
            expected.append((oid, "second_pickup"))
        expected.append((oid, "dropoff"))
    return Counter(expected)


def _force_overdue(state, at, dispatched):
    """Fill available slots before a response could expose an idle overdue order."""
    overdue = sorted((order for order in state["orders"].values()
                      if order["status"] == "placed" and order["promised_by"] < at),
                     key=lambda order: (order["promised_by"], order["order_id"]))
    for order in overdue:
        available = [cid for cid, courier in state["couriers"].items()
                     if not courier["offline"] and on_shift(courier, at) and
                     len(courier["order_ids"]) < courier["capacity"]]
        if not available:
            break
        oid = order["order_id"]
        cid = min(available)
        for plan in state["queues"].values():
            plan[:] = [stop for stop in plan if stop["order_id"] != oid]
        state["queues"][cid].extend(order_stops(oid, order))
        order.update(status="dispatched", courier_id=cid, dispatched_at=at)
        state["dispatch_history"].setdefault(oid, []).append([at, cid])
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
        if courier["offline"] or not on_shift(courier, at):
            continue
        pinned_index = (state["queues"][cid].index(courier["route"][0])
                        if courier["route"] else -1)
        for index, stop in enumerate(state["queues"][cid]):
            if len(courier["order_ids"]) >= courier["capacity"]:
                break
            if stop["action"] != "pickup":
                continue
            oid = stop["order_id"]
            order = state["orders"][oid]
            if order["status"] != "placed":
                continue
            if at < order["ready_at"] - DISPATCH_WINDOW:
                continue
            if index < pinned_index:
                continue
            order.update(status="dispatched", courier_id=cid, dispatched_at=at)
            state["dispatch_history"].setdefault(oid, []).append([at, cid])
            courier["order_ids"].append(oid)
            dispatched.append({"courier_id": cid, "order_id": oid})
    routes = []
    for cid in sorted(state["couriers"]):
        courier = state["couriers"][cid]
        held = set(courier["order_ids"])
        new_route = [dict(stop) for stop in state["queues"][cid]
                     if stop["order_id"] in held]
        # A far-future planned pickup can be passed over for publication. Keep
        # the actual next stop first in the plan once a nearer order departs.
        if new_route and state["queues"][cid][:1] != new_route[:1]:
            state["queues"][cid] = new_route + [dict(stop) for stop in state["queues"][cid]
                                                 if stop["order_id"] not in held]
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
                             "to_pickup" if new_route[0]["action"] in ("pickup", "second_pickup")
                             else "to_dropoff")
        if cid == reporting_cid or not before and new_route:
            state["departed_at"][cid] = at if new_route else None
        elif not new_route:
            state["departed_at"][cid] = None
        if new_route != before or cid == reporting_cid:
            routes.append({"courier_id": cid, "stops": new_route})
    return dispatched, routes

def exchange_strategy(move_budget=32, wall_cutoff_seconds=0.02, min_couriers=2):
    """Stage-1 exchange carried into stop-pair plans for unheld orders only.

    A deterministic evaluated-move count is the normal bound. The clock is an
    additional safety cutoff. The best valid insertion is always the fallback.
    """
    def select(state, order_id, at):
        baseline = choose(state, order_id, at)
        if len(state["couriers"]) < min_couriers:
            return baseline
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
            original_value = plan_value(state, cid, original, at)
            candidate_value = plan_value(state, cid, candidate, at)
            if original_value is not None and candidate_value is not None:
                best_gain = candidate_value - original_value

        new_restaurant = state["restaurants"][state["orders"][order_id]["restaurant_id"]]["location"]
        source_ids = sorted(state["couriers"],
                            key=lambda cid: (travel(state["couriers"][cid]["location"], new_restaurant, at, state["traffic"]), cid))[:8]
        best = None
        attempts = 0
        for source in source_ids:
            if time.perf_counter() >= deadline:
                break
            if state["couriers"][source]["offline"]:
                continue
            source_plan = state["queues"][source]
            source_value = plan_value(state, source, source_plan, at)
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
                                 key=lambda cid: (travel(state["couriers"][cid]["location"], old_restaurant, at, state["traffic"]), cid))[:16]
                for p in range(first_source, len(base) + 1):
                    for d in range(p + 1, len(base) + 2):
                        if time.perf_counter() >= deadline:
                            break
                        inserted = base[:p] + [pickup] + base[p:]
                        inserted = inserted[:d] + [dropoff] + inserted[d:]
                        source_new_value = plan_value(state, source, inserted, at)
                        if source_new_value is None:
                            continue
                        for target in targets:
                            if target == source or state["couriers"][target]["offline"]:
                                continue
                            if attempts >= move_budget or time.perf_counter() >= deadline:
                                break
                            target_plan = state["queues"][target]
                            target_value = plan_value(state, target, target_plan, at)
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
                                    moved_value = plan_value(state, target, moved, at)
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
    return select
