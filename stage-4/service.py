"""HTTP-independent operations, ordering, idempotency and state transitions."""

import copy
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, unquote

from model import ApiError, blocks, fail, integer, location, named, nonempty, reset_state, split, travel, value
from policy import (choose, choose_two, exchange_strategy, order_stops, publish,
                    reoptimize_after_report, repair_unheld_pair_after_report, stop_location)


small_fleet_exchange = exchange_strategy(move_budget=104)

EXPORT_KEYS = {"dispatch-stage-1-v1": b"dispatch-stage-1-export-v1",
               "dispatch-stage-2-v1": b"dispatch-stage-2-export-v1",
               "dispatch-stage-3-v1": b"dispatch-stage-3-export-v1",
               "dispatch-stage-4-v1": b"dispatch-stage-4-export-v1"}
EXPORT_FORMAT = "dispatch-stage-4-v1"
STATUSES = {"placed", "dispatched", "picked_up", "delivered", "cancelled"}


def error_response(exc):
    return exc.status, {"error": {"code": exc.code, "message": exc.code.replace("_", " ")}}


def order_eta(state, order):
    if order["status"] not in ("dispatched", "picked_up"):
        return None
    cid = order["courier_id"]
    courier = state["couriers"][cid]
    when = state["departed_at"].get(cid)
    if when is None:
        when = state["at"]
    here = courier["location"]
    for index, stop in enumerate(courier["route"]):
        destination = stop_location(state, stop)
        arrival = when + travel(here, destination, when, state["traffic"])
        if index == 0:
            arrival = max(arrival, state["at"])
        current = state["orders"][stop["order_id"]]
        ready = (current["ready_at"] if stop["action"] == "pickup" else
                 current["second_ready_at"] if stop["action"] == "second_pickup" else 0)
        when = max(arrival, ready)
        if stop["order_id"] == order["order_id"] and stop["action"] == "dropoff":
            return when
        here = destination
    raise AssertionError("active order lacks its dropoff")


def public_order(state, order):
    result = copy.deepcopy(order)
    result["eta"] = order_eta(state, order)
    return result


def order_as_of(state, order, at):
    if order["placed_at"] > at:
        fail("not_found", 404)
    snapshot = copy.deepcopy(order)
    for field in ("picked_up_at", "second_picked_up_at", "delivered_at",
                  "cancelled_at"):
        if snapshot[field] is not None and snapshot[field] > at:
            snapshot[field] = None
    dispatches = [item for item in state["dispatch_history"].get(order["order_id"], [])
                  if item[0] <= at]
    if dispatches:
        snapshot["dispatched_at"] = dispatches[-1][0] if dispatches[-1][1] else None
        snapshot["courier_id"] = dispatches[-1][1]
    else:
        snapshot["dispatched_at"] = None
        snapshot["courier_id"] = None
    both_picked = snapshot["picked_up_at"] is not None and (
        snapshot["second_restaurant_id"] is None or
        snapshot["second_picked_up_at"] is not None)
    snapshot["status"] = ("cancelled" if snapshot["cancelled_at"] is not None else
                          "delivered" if snapshot["delivered_at"] is not None else
                          "picked_up" if both_picked else
                          "dispatched" if snapshot["dispatched_at"] is not None else
                          "placed")
    snapshot["eta"] = None
    return snapshot


def summary_as_of(state, at):
    result = {"at": at, "accepted": 0, "cancelled": 0, "delivered": 0, "value": 0,
              "restaurant_total": 0, "courier_total": 0, "platform_total": 0}
    for order in state["orders"].values():
        if order["placed_at"] > at:
            continue
        result["accepted"] += 1
        if order["cancelled_at"] is not None and order["cancelled_at"] <= at:
            result["cancelled"] += 1
            continue
        delivered = order["delivered_at"]
        if delivered is not None and delivered <= at:
            result["delivered"] += 1
            result["value"] += value(order, delivered)
        elif at > order["promised_by"] + 1800:
            result["value"] -= order["price"] // 2
    for entry in state["ledger"]:
        if state["orders"][entry["order_id"]]["delivered_at"] <= at:
            result["restaurant_total"] += entry["restaurant"] + entry["second_restaurant"]
            result["courier_total"] += entry["courier"]
            result["platform_total"] += entry["platform"]
    return result


def upgrade_stage1_state(source):
    """Convert a signed Stage 1 export without changing completed responses."""
    state = copy.deepcopy(source)
    pay = {oid: 0 for oid in state["orders"]}
    departed = {}
    plans = {}
    for cid, courier in state["couriers"].items():
        held_id = courier["order_id"]
        route = []
        if held_id is not None:
            order = state["orders"][held_id]
            if courier["status"] == "to_pickup":
                route.append({"order_id": held_id, "action": "pickup"})
                departed[cid] = order["dispatched_at"]
            else:
                departed[cid] = order["picked_up_at"]
            route.append({"order_id": held_id, "action": "dropoff"})
        else:
            departed[cid] = None
        courier["capacity"] = 1
        courier["order_ids"] = [held_id] if held_id is not None else []
        courier["route"] = route
        plan = list(route)
        for oid in state["queues"][cid]:
            plan.extend(({"order_id": oid, "action": "pickup"},
                         {"order_id": oid, "action": "dropoff"}))
        plans[cid] = plan
    state["queues"] = plans
    state["travel_pay"] = pay
    state["departed_at"] = departed
    return state


def upgrade_prior_state(source, stage1=False):
    state = upgrade_stage1_state(source) if stage1 else copy.deepcopy(source)
    state["traffic"] = [{"from": 0, "seconds_per_block": 20}]
    last_reports = {cid: None for cid in state["couriers"]}
    for courier in state["couriers"].values():
        courier["shift"] = None
    for order in state["orders"].values():
        order["scheduled_for"] = None
        cid = order["courier_id"]
        if cid is not None:
            for field in ("picked_up_at", "delivered_at"):
                timestamp = order[field]
                if timestamp is not None and (last_reports[cid] is None or timestamp > last_reports[cid]):
                    last_reports[cid] = timestamp
    state["last_report_at"] = last_reports
    return state


def upgrade_stage4_state(source, stage1=False):
    """Add Stage 4 fields without changing an earlier completed response."""
    state = copy.deepcopy(source)
    for courier in state["couriers"].values():
        courier["offline"] = False
    history = {}
    for oid, order in state["orders"].items():
        order.update(cancelled_at=None, second_restaurant_id=None,
                     second_ready_at=None, second_picked_up_at=None)
        history[oid] = ([[order["dispatched_at"], order["courier_id"]]]
                        if order["dispatched_at"] is not None else [])
    for entry in state["ledger"]:
        entry["second_restaurant_id"] = None
        entry["second_restaurant"] = 0
    state["dispatch_history"] = history
    state["last_report"] = {cid: None for cid in state["couriers"]}
    # Earlier exports contain completed report requests and their courier
    # responses, but not Stage 4's undo snapshot. Reconstruct the last stop
    # of each courier so undo is available immediately after an upgrade.
    reports = {cid: [] for cid in state["couriers"]}
    for completed in state["retry"].values():
        path = completed["path"].split("/")
        if (completed["status"] != 200 or len(path) != 4 or
                path[1] != "couriers" or path[3] != "reports" or
                path[2] not in reports):
            continue
        request = json.loads(completed["body"])
        if request.get("event") in ("picked_up", "delivered"):
            reports[path[2]].append((request, completed["response"]))
    seeds = {item["courier_id"]: item["location"]
             for item in state["seed"]["couriers"]}
    for cid, candidates in reports.items():
        last_at = state["last_report_at"].get(cid)
        if last_at is None:
            continue
        courier = state["couriers"][cid]
        matching = [(request, response) for request, response in candidates
                    if request["at"] == last_at and
                    response["courier"]["location"] == courier["location"]]
        if not matching:
            continue
        request, response = max(matching, key=lambda pair: (
            pair[1]["courier"]["delivered_count"] == courier["delivered_count"],
            pair[0]["event"] == "delivered"))
        previous = [pair for pair in candidates if pair[0]["at"] < last_at]
        prior_location = (max(previous, key=lambda pair: pair[0]["at"])[1]["courier"]["location"]
                          if previous else seeds[cid])
        newly_issued = {item["order_id"] for item in response["dispatches"]
                        if item["courier_id"] == cid}
        response_ids = response["courier"].get("order_ids")
        if response_ids is None:
            current_id = response["courier"]["order_id"]
            response_ids = [current_id] if current_id is not None else []
        before_ids = [oid for oid in response_ids
                      if oid not in newly_issued]
        oid = request["order_id"]
        if request["event"] == "delivered":
            before_ids.append(oid)
            before_ids.sort(key=lambda item: (state["orders"][item]["dispatched_at"], item))
        later_issued = [item for item in courier["order_ids"] if item not in before_ids]
        destination = courier["location"]
        onboard = [item for item in before_ids
                   if item != oid or request["event"] == "delivered"
                   if state["orders"][item]["picked_up_at"] is not None and
                   (state["orders"][item]["delivered_at"] is None or
                    state["orders"][item]["delivered_at"] >= last_at)]
        # Stage 1 had no shared-leg accumulator. Its upgrade starts pay at
        # zero, so there is no accrued leg share to reverse from that export.
        share = (10 * blocks(prior_location, destination) // len(onboard)
                 if onboard and not stage1 else 0)
        state["last_report"][cid] = {
            "event": "stop", "action": request["event"], "order_id": oid,
            "location": copy.deepcopy(prior_location), "order_ids": before_ids,
            "delivered_count": courier["delivered_count"] -
                               (1 if request["event"] == "delivered" else 0),
            "pay_delta": {item: share for item in onboard},
            "new_dispatches": later_issued, "response_at": state["at"]}
    return state


def release_order(state, oid, at):
    order = state["orders"][oid]
    order.update(status="placed", courier_id=None, dispatched_at=None)
    state["dispatch_history"].setdefault(oid, []).append([at, None])


def replan_orders(state, order_ids, at, exclude=None, wall_cutoff_seconds=0.15):
    """Reinsert released and stranded planned orders within one hard response budget."""
    deadline = time.perf_counter() + wall_cutoff_seconds
    changed = False
    for oid in sorted(set(order_ids),
                      key=lambda item: (state["orders"][item]["promised_by"], item)):
        if time.perf_counter() >= deadline:
            break
        order = state["orders"][oid]
        if order["status"] != "placed":
            continue
        remaining = max(0.001, min(0.04, deadline - time.perf_counter()))
        if order["second_restaurant_id"]:
            choice = choose_two(state, oid, at, wall_cutoff_seconds=remaining)
            if choice is not None:
                cid, plan = choice
                if cid != exclude:
                    state["queues"][cid] = plan
                    changed = True
        else:
            choice = choose(state, oid, at, wall_cutoff_seconds=remaining)
            if choice is not None:
                cid, p, d = choice
                if cid != exclude:
                    plan = state["queues"][cid]
                    plan.insert(p, {"order_id": oid, "action": "pickup"})
                    plan.insert(d, {"order_id": oid, "action": "dropoff"})
                    changed = True
    return changed


class Service:
    def __init__(self, store):
        self.store = store

    def export_json(self):
        """Serialize one immutable HTTP snapshot and sign those exact state bytes."""
        canonical = json.dumps(self.store.state, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        signature = hmac.new(EXPORT_KEYS[EXPORT_FORMAT], canonical,
                             hashlib.sha256).hexdigest().encode("ascii")
        return (b'{"format":"dispatch-stage-4-v1","state":' + canonical +
                b',"signature":"' + signature + b'"}')

    def _actor(self, state, token):
        if token == state["seed"]["ops_token"]:
            return "ops", "ops"
        for ident, item in state["customers"].items():
            if token == item["token"]:
                return "customer", ident
        for item in state["seed"]["couriers"]:
            if token == item["token"]:
                return "courier", item["courier_id"]
        fail("unauthenticated", 401)

    @staticmethod
    def _parse(raw):
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError, TypeError):
            fail()

    @staticmethod
    def _queries(query, allowed):
        params = parse_qs(query, keep_blank_values=True)
        if set(params) - set(allowed) or any(len(v) != 1 for v in params.values()):
            fail()
        return {key: vals[0] for key, vals in params.items()}

    @staticmethod
    def _page(items, params, index):
        limit = params.get("limit", "50")
        if not limit.isdecimal() or len(limit) > 3: fail()
        limit = integer(int(limit), 1, 200)
        after = params.get("after")
        if after is not None:
            if after not in index: fail()
            items = items[index[after]+1:]
        return items[:limit], len(items) > limit

    def _as_of(self, query, state):
        params = self._queries(query, ("as_of",))
        if "as_of" not in params:
            return state["at"]
        raw = params["as_of"]
        if not raw.isascii() or not raw.isdecimal():
            fail()
        try:
            return integer(int(raw), 0, state["at"])
        except ValueError:
            fail()

    def handle(self, method, path, query, token, raw, key):
        """Return (status, JSON body or None). Caller serializes after this method."""
        state = self.store.state
        if method == "GET" and path == "/health":
            return 200, {"status": "ok"}
        if path == "/_test/export" and method == "GET":
            return 200, json.loads(self.export_json())
        if path == "/_test/reset" and method == "POST":
            body = self._parse(raw)
            new_state = reset_state(body)
            self.store.save(new_state)
            return 204, None
        if path == "/_test/import" and method == "POST":
            body = self._parse(raw)
            if (not isinstance(body, dict) or set(body) != {"format", "state", "signature"}
                    or not isinstance(body["format"], str)
                    or body["format"] not in EXPORT_KEYS
                    or not isinstance(body["state"], dict)
                    or not isinstance(body["signature"], str)):
                fail()
            canonical = json.dumps(body["state"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            signature = hmac.new(EXPORT_KEYS[body["format"]], canonical.encode(),
                                 hashlib.sha256).hexdigest()
            if not hmac.compare_digest(body["signature"], signature): fail()
            imported = (upgrade_prior_state(body["state"], stage1=True)
                        if body["format"] == "dispatch-stage-1-v1" else
                        upgrade_prior_state(body["state"])
                        if body["format"] == "dispatch-stage-2-v1" else
                        copy.deepcopy(body["state"]))
            if body["format"] != EXPORT_FORMAT:
                imported = upgrade_stage4_state(
                    imported, stage1=body["format"] == "dispatch-stage-1-v1")
            self.store.save(imported)
            return 204, None

        if not isinstance(token, str) or not token.startswith("Bearer "):
            fail("unauthenticated", 401)
        actor, actor_id = self._actor(state, token[7:])
        parts = [unquote(part) for part in path.strip("/").split("/")]
        route = None
        ident = None
        if path == "/orders" and method == "POST": route = "place"
        elif path == "/orders" and method == "GET": route = "orders"
        elif len(parts) == 2 and parts[0] == "orders" and method == "GET": route, ident = "order", parts[1]
        elif len(parts) == 3 and parts[0] == "orders" and parts[2] == "cancel" and method == "POST": route, ident = "cancel", parts[1]
        elif len(parts) == 2 and parts[0] == "couriers" and method == "GET": route, ident = "courier", parts[1]
        elif path == "/couriers" and method == "GET": route = "couriers"
        elif len(parts) == 3 and parts[0] == "couriers" and parts[2] == "reports" and method == "POST": route, ident = "report", parts[1]
        elif path == "/ticks" and method == "POST": route = "tick"
        elif path == "/ledger" and method == "GET": route = "ledger"
        elif path == "/summary" and method == "GET": route = "summary"
        if route is None: fail("not_found", 404)

        if route in ("place", "order", "cancel"):
            if actor != "customer" and actor != "ops": fail("forbidden", 403)
            if route in ("place", "cancel") and actor != "customer": fail("forbidden", 403)
        elif route in ("report", "courier"):
            if actor not in ("courier", "ops") or (route == "report" and actor != "courier"):
                fail("forbidden", 403)
            if actor == "courier" and ident != actor_id: fail("forbidden", 403)
        elif actor != "ops": fail("forbidden", 403)

        if route in ("order", "cancel"):
            if ident not in state["orders"] or (actor == "customer" and state["orders"][ident]["customer_id"] != actor_id):
                fail("not_found", 404)
        if route in ("courier", "report") and ident not in state["couriers"]:
            fail("not_found", 404)

        if route == "order":
            at = self._as_of(query, state)
            if "as_of" in self._queries(query, ("as_of",)):
                return 200, order_as_of(state, state["orders"][ident], at)
            return 200, public_order(state, state["orders"][ident])
        if route == "courier": return 200, copy.deepcopy(state["couriers"][ident])
        if route == "couriers":
            return 200, {"couriers": [copy.deepcopy(state["couriers"][cid])
                                      for cid in sorted(state["couriers"])]}
        if route == "summary":
            return 200, summary_as_of(state, self._as_of(query, state))
        if route == "orders":
            params = self._queries(query, ("status", "limit", "after"))
            if "status" in params and params["status"] not in STATUSES: fail()
            ordered = sorted(state["orders"].values(), key=lambda o: (o["placed_at"], o["order_id"]))
            index = {o["order_id"]: i for i, o in enumerate(ordered)}
            after = params.get("after")
            if after is not None:
                if after not in index: fail()
                ordered = ordered[index[after]+1:]
            if "status" in params:
                ordered = [o for o in ordered if o["status"] == params["status"]]
            page, more = self._page(ordered, {k:v for k,v in params.items() if k != "after"}, {})
            return 200, {"orders": [public_order(state, order) for order in page],
                         "has_more": more}
        if route == "ledger":
            params = self._queries(query, ("limit", "after"))
            entries = state["ledger"]
            index = {o["order_id"]: i for i, o in enumerate(entries)}
            page, more = self._page(entries, params, index)
            return 200, {"entries": copy.deepcopy(page), "has_more": more}

        body = self._parse(raw)
        if route == "place":
            required = {"restaurant_id", "dropoff", "price", "at"}
            if not isinstance(body, dict) or not required <= set(body) or (
                    set(body) - required - {"scheduled_for", "second_restaurant_id"}):
                fail()
            nonempty(body["restaurant_id"])
            if body["restaurant_id"] not in state["restaurants"]: fail()
            if "second_restaurant_id" in body:
                nonempty(body["second_restaurant_id"])
                if (body["second_restaurant_id"] not in state["restaurants"] or
                        body["second_restaurant_id"] == body["restaurant_id"]):
                    fail()
            location(body["dropoff"])
            integer(body["price"], 1000, 100000)
            integer(body["at"])
            if "scheduled_for" in body:
                integer(body["scheduled_for"])
                if body["scheduled_for"] < body["at"] + state["restaurants"][body["restaurant_id"]]["prep_seconds"]:
                    fail()
        elif route == "report":
            if not isinstance(body, dict) or type(body.get("event")) is not str:
                fail()
            if body["event"] == "offline":
                named(body, ("event", "at"))
            elif body["event"] in ("picked_up", "second_picked_up", "delivered", "undo"):
                named(body, ("event", "order_id", "at"))
                nonempty(body["order_id"])
            else:
                fail()
            integer(body["at"])
        else:
            named(body, ("at",))
            integer(body["at"])
        if not isinstance(key, str) or not 1 <= len(key) <= 200: fail()
        retry_id = json.dumps((actor, actor_id, key), separators=(",", ":"))
        signature = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        old = state["retry"].get(retry_id)
        if old:
            if old["path"] != path or old["body"] != signature:
                fail("idempotency_key_reuse", 409)
            return old["status"], copy.deepcopy(old["response"])
        working = state
        dirty_orders, dirty_couriers, dirty_pay, dirty_history = set(), set(), set(), set()
        queues_changed = False
        ledger_entry = None
        ledger_replace = False
        try:
            if route == "report":
                if body["event"] in ("offline", "undo"):
                    if body["at"] < state["at"]:
                        fail("stale_time", 409)
                else:
                    previous = state["last_report_at"].get(ident)
                    if previous is not None and body["at"] < previous:
                        fail("stale_time", 409)
                if body["event"] in ("picked_up", "second_picked_up"):
                    dispatched_at = state["orders"].get(body["order_id"], {}).get("dispatched_at")
                    if dispatched_at is not None and body["at"] < dispatched_at:
                        fail("stale_time", 409)
            elif body["at"] < state["at"]:
                fail("stale_time", 409)
            at = body["at"]
            if route == "place":
                restaurant = working["restaurants"][body["restaurant_id"]]
                order_id = f"o{working['next_id']:08d}"
                ready = body.get("scheduled_for", at + restaurant["prep_seconds"])
                second_id = body.get("second_restaurant_id")
                second_ready = (None if second_id is None else
                                body.get("scheduled_for", at + working["restaurants"][second_id]["prep_seconds"]))
                promise_ready = max(ready, second_ready) if second_id else ready
                if second_id:
                    second_location = working["restaurants"][second_id]["location"]
                    promised = (promise_ready +
                                travel(restaurant["location"], second_location, promise_ready,
                                       working["traffic"]) +
                                travel(second_location, body["dropoff"], promise_ready,
                                       working["traffic"]) + 900)
                else:
                    promised = ready + travel(restaurant["location"], body["dropoff"],
                                              ready, working["traffic"]) + 900
                order = {"order_id": order_id, "customer_id": actor_id,
                         "restaurant_id": body["restaurant_id"], "dropoff": copy.deepcopy(body["dropoff"]),
                         "price": body["price"], "status": "placed", "placed_at": at,
                         "ready_at": ready,
                         "promised_by": promised,
                         "scheduled_for": body.get("scheduled_for"),
                         "second_restaurant_id": second_id, "second_ready_at": second_ready,
                         "second_picked_up_at": None, "cancelled_at": None,
                         "courier_id": None, "dispatched_at": None, "picked_up_at": None,
                         "delivered_at": None}
                working["orders"][order_id] = order
                working["dispatch_history"][order_id] = []
                fleet_size = len(working["couriers"])
                if second_id:
                    choice = choose_two(working, order_id, at)
                else:
                    selector = small_fleet_exchange if 16 <= fleet_size <= 24 else choose
                    choice = selector(working, order_id, at)
                if choice is None:
                    del working["orders"][order_id]
                    del working["dispatch_history"][order_id]
                    fail("no_capacity", 409)
                if second_id:
                    cid, plan = choice
                    working["queues"][cid] = plan
                else:
                    cid, pickup_pos, dropoff_pos = choice
                    plan = working["queues"][cid]
                    plan.insert(pickup_pos, {"order_id": order_id, "action": "pickup"})
                    plan.insert(dropoff_pos, {"order_id": order_id, "action": "dropoff"})
                working["travel_pay"][order_id] = 0
                dirty_pay.add(order_id)
                queues_changed = True
                working["next_id"] += 1
                working["at"] = at
                issued, routes = publish(working, at)
                dirty_orders.add(order_id)
                dirty_history.add(order_id)
                status, response = 201, {"order": public_order(working, order),
                                         "dispatches": issued, "routes": routes}
            elif route == "cancel":
                order = working["orders"][ident]
                if order["status"] != "placed":
                    fail("too_late", 409)
                order.update(status="cancelled", cancelled_at=at)
                for plan in working["queues"].values():
                    plan[:] = [stop for stop in plan if stop["order_id"] != ident]
                queues_changed = True
                working["at"] = at
                issued, routes = publish(working, at)
                dirty_orders.add(ident)
                status, response = 200, {"order": public_order(working, order),
                                         "dispatches": issued, "routes": routes}
            elif route == "report":
                courier = working["couriers"][ident]
                event = body["event"]
                if event == "offline":
                    if courier["offline"]:
                        fail("wrong_state", 409)
                    prior = working["last_report"].get(ident)
                    if courier["order_ids"] and not (
                            prior and prior["event"] == "stop" and
                            prior["response_at"] == at):
                        fail("wrong_state", 409)
                    stranded = {stop["order_id"] for stop in working["queues"][ident]
                                if working["orders"][stop["order_id"]]["status"] == "placed"}
                    released = []
                    for oid in list(courier["order_ids"]):
                        held = working["orders"][oid]
                        if held["picked_up_at"] is None and held["second_picked_up_at"] is None:
                            release_order(working, oid, at)
                            courier["order_ids"].remove(oid)
                            released.append(oid)
                            dirty_orders.add(oid)
                            dirty_history.add(oid)
                    removed = stranded | set(released)
                    working["queues"][ident] = [stop for stop in working["queues"][ident]
                                                  if stop["order_id"] not in removed]
                    courier["offline"] = True
                    working["at"] = at
                    working["last_report_at"][ident] = at
                    working["last_report"][ident] = {"event": "offline"}
                    queues_changed = True
                    replan_orders(working, removed, at)
                    issued, routes = publish(working, at, reporting_cid=ident)
                elif event == "undo":
                    prior = working["last_report"].get(ident)
                    if not prior or prior["event"] != "stop":
                        fail("wrong_state", 409)
                    if body["order_id"] != prior["order_id"]:
                        fail("wrong_order", 409)
                    restored = working["orders"][prior["order_id"]]
                    released = sorted(set(prior["new_dispatches"]))
                    for oid in released:
                        if oid in courier["order_ids"]:
                            courier["order_ids"].remove(oid)
                        release_order(working, oid, at)
                        dirty_orders.add(oid)
                        dirty_history.add(oid)
                    for oid, pay in prior["pay_delta"].items():
                        working["travel_pay"][oid] -= pay
                        dirty_pay.add(oid)
                    field = {"picked_up": "picked_up_at",
                             "second_picked_up": "second_picked_up_at",
                             "delivered": "delivered_at"}[prior["action"]]
                    restored[field] = None
                    restored["status"] = ("picked_up" if restored["picked_up_at"] is not None and
                                          (restored["second_restaurant_id"] is None or
                                           restored["second_picked_up_at"] is not None)
                                          else "dispatched")
                    if prior["action"] == "delivered":
                        courier["delivered_count"] = prior["delivered_count"]
                        working["ledger"] = [entry for entry in working["ledger"]
                                             if entry["order_id"] != prior["order_id"]]
                        ledger_replace = True
                    courier["order_ids"] = list(prior["order_ids"])
                    courier["location"] = copy.deepcopy(prior["location"])
                    restored_stop = {"order_id": prior["order_id"],
                                     "action": {"picked_up": "pickup",
                                                "second_picked_up": "second_pickup",
                                                "delivered": "dropoff"}[prior["action"]]}
                    working["queues"][ident] = ([restored_stop] +
                        [stop for stop in working["queues"][ident]
                         if stop["order_id"] not in released and stop != restored_stop])
                    courier["route"] = ([restored_stop] +
                        [stop for stop in courier["route"]
                         if stop["order_id"] not in released and stop != restored_stop])
                    working["at"] = at
                    working["last_report_at"][ident] = at
                    working["last_report"][ident] = {"event": "undo"}
                    queues_changed = True
                    replan_orders(working, released, at)
                    issued, routes = publish(working, at, reporting_cid=ident)
                    if courier["route"][:1] != [restored_stop]:
                        raise AssertionError("undo did not preserve the restored stop")
                    dirty_orders.add(prior["order_id"])
                else:
                    oid = body["order_id"]
                    if oid not in courier["order_ids"]:
                        fail("wrong_order", 409)
                    first = courier["route"][0] if courier["route"] else None
                    expected_action = {"picked_up": "pickup",
                                       "second_picked_up": "second_pickup",
                                       "delivered": "dropoff"}[event]
                    if first != {"order_id": oid, "action": expected_action}:
                        fail("wrong_state", 409)
                    order = working["orders"][oid]
                    ready = (order["ready_at"] if event == "picked_up" else
                             order["second_ready_at"] if event == "second_picked_up" else 0)
                    if event != "delivered" and at < ready:
                        fail("not_ready", 409)
                    prior = {"event": "stop", "action": event, "order_id": oid,
                             "location": copy.deepcopy(courier["location"]),
                             "order_ids": list(courier["order_ids"]),
                             "delivered_count": courier["delivered_count"],
                             "pay_delta": {}, "new_dispatches": [],
                             "response_at": max(working["at"], at)}
                    onboard = [held_id for held_id in courier["order_ids"]
                               if working["orders"][held_id]["picked_up_at"] is not None or
                               working["orders"][held_id]["second_picked_up_at"] is not None]
                    if onboard:
                        destination = stop_location(working, first)
                        leg_blocks = blocks(courier["location"], destination)
                        share = 10 * leg_blocks // len(onboard)
                        for held_id in onboard:
                            working["travel_pay"][held_id] += share
                            prior["pay_delta"][held_id] = share
                            dirty_pay.add(held_id)
                    assert working["queues"][ident][0] == first
                    working["queues"][ident].pop(0)
                    courier["route"].pop(0)
                    queues_changed = True
                    if event == "picked_up":
                        order["picked_up_at"] = at
                        courier["location"] = copy.deepcopy(
                            working["restaurants"][order["restaurant_id"]]["location"])
                    elif event == "second_picked_up":
                        order["second_picked_up_at"] = at
                        courier["location"] = copy.deepcopy(
                            working["restaurants"][order["second_restaurant_id"]]["location"])
                    else:
                        order.update(status="delivered", delivered_at=at)
                        courier["location"] = copy.deepcopy(order["dropoff"])
                        courier["order_ids"].remove(oid)
                        courier["delivered_count"] += 1
                        ledger_entry = split(order, working["travel_pay"][oid])
                        working["ledger"].append(ledger_entry)
                    if event != "delivered":
                        order["status"] = ("picked_up" if order["picked_up_at"] is not None and
                                           (order["second_restaurant_id"] is None or
                                            order["second_picked_up_at"] is not None)
                                           else "dispatched")
                    working["at"] = max(working["at"], at)
                    working["last_report_at"][ident] = at
                    working["last_report"][ident] = prior
                    reoptimize_after_report(working, ident, working["at"])
                    queues_changed = repair_unheld_pair_after_report(working, ident,
                                                                       working["at"]) or queues_changed
                    issued, routes = publish(working, working["at"], reporting_cid=ident)
                    dirty_orders.add(oid)
                dirty_couriers.add(ident)
                status, response = 200, {"courier": copy.deepcopy(courier),
                                         "dispatches": issued, "routes": routes}
            else:
                working["at"] = at
                issued, routes = publish(working, at)
                status, response = 200, {"dispatches": issued, "routes": routes}
            for item in issued:
                dirty_orders.add(item["order_id"])
                dirty_couriers.add(item["courier_id"])
                dirty_history.add(item["order_id"])
                last = working["last_report"].get(item["courier_id"])
                if last and last["event"] == "stop":
                    last["new_dispatches"].append(item["order_id"])
            for item in routes:
                dirty_couriers.add(item["courier_id"])
            queues_changed = queues_changed or bool(issued)
        except ApiError as exc:
            status, response = error_response(exc)
        working["retry"][retry_id] = {"path": path, "body": signature,
                                      "status": status, "response": copy.deepcopy(response)}
        self.store.save_delta(working, dirty_orders, dirty_couriers, dirty_pay,
                              dirty_history, queues_changed, ledger_entry,
                              ledger_replace, retry_id)
        return status, response
