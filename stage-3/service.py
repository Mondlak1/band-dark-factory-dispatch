"""HTTP-independent operations, ordering, idempotency and state transitions."""

import copy
import hashlib
import hmac
import json
from urllib.parse import parse_qs, unquote

from model import ApiError, blocks, fail, integer, location, named, nonempty, reset_state, split, travel, value
from policy import (choose, exchange_strategy, publish, reoptimize_after_report,
                    repair_unheld_pair_after_report, stop_location)


small_fleet_exchange = exchange_strategy(move_budget=104)

EXPORT_KEYS = {"dispatch-stage-1-v1": b"dispatch-stage-1-export-v1",
               "dispatch-stage-2-v1": b"dispatch-stage-2-export-v1",
               "dispatch-stage-3-v1": b"dispatch-stage-3-export-v1"}
EXPORT_FORMAT = "dispatch-stage-3-v1"
STATUSES = {"placed", "dispatched", "picked_up", "delivered"}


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
        when = max(arrival, current["ready_at"]) if stop["action"] == "pickup" else arrival
        if stop["order_id"] == order["order_id"] and stop["action"] == "dropoff":
            return when
        here = destination
    raise AssertionError("active order lacks its dropoff")


def public_order(state, order):
    result = copy.deepcopy(order)
    result["eta"] = order_eta(state, order)
    return result


def order_as_of(order, at):
    if order["placed_at"] > at:
        fail("not_found", 404)
    snapshot = copy.deepcopy(order)
    for field in ("dispatched_at", "picked_up_at", "delivered_at"):
        if snapshot[field] is not None and snapshot[field] > at:
            snapshot[field] = None
    if snapshot["dispatched_at"] is None:
        snapshot["courier_id"] = None
    snapshot["status"] = ("delivered" if snapshot["delivered_at"] is not None else
                          "picked_up" if snapshot["picked_up_at"] is not None else
                          "dispatched" if snapshot["dispatched_at"] is not None else
                          "placed")
    snapshot["eta"] = None
    return snapshot


def summary_as_of(state, at):
    result = {"at": at, "accepted": 0, "delivered": 0, "value": 0,
              "restaurant_total": 0, "courier_total": 0, "platform_total": 0}
    for order in state["orders"].values():
        if order["placed_at"] > at:
            continue
        result["accepted"] += 1
        delivered = order["delivered_at"]
        if delivered is not None and delivered <= at:
            result["delivered"] += 1
            result["value"] += value(order, delivered)
        elif at > order["promised_by"] + 1800:
            result["value"] -= order["price"] // 2
    for entry in state["ledger"]:
        if state["orders"][entry["order_id"]]["delivered_at"] <= at:
            for field in ("restaurant", "courier", "platform"):
                result[field + "_total"] += entry[field]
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


class Service:
    def __init__(self, store):
        self.store = store

    def export_json(self):
        """Serialize one immutable HTTP snapshot and sign those exact state bytes."""
        canonical = json.dumps(self.store.state, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        signature = hmac.new(EXPORT_KEYS[EXPORT_FORMAT], canonical,
                             hashlib.sha256).hexdigest().encode("ascii")
        return (b'{"format":"dispatch-stage-3-v1","state":' + canonical +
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
        elif len(parts) == 2 and parts[0] == "couriers" and method == "GET": route, ident = "courier", parts[1]
        elif path == "/couriers" and method == "GET": route = "couriers"
        elif len(parts) == 3 and parts[0] == "couriers" and parts[2] == "reports" and method == "POST": route, ident = "report", parts[1]
        elif path == "/ticks" and method == "POST": route = "tick"
        elif path == "/ledger" and method == "GET": route = "ledger"
        elif path == "/summary" and method == "GET": route = "summary"
        if route is None: fail("not_found", 404)

        if route in ("place", "order"):
            if actor != "customer" and actor != "ops": fail("forbidden", 403)
            if route == "place" and actor != "customer": fail("forbidden", 403)
        elif route in ("report", "courier"):
            if actor not in ("courier", "ops") or (route == "report" and actor != "courier"):
                fail("forbidden", 403)
            if actor == "courier" and ident != actor_id: fail("forbidden", 403)
        elif actor != "ops": fail("forbidden", 403)

        if route == "order":
            if ident not in state["orders"] or (actor == "customer" and state["orders"][ident]["customer_id"] != actor_id):
                fail("not_found", 404)
        if route in ("courier", "report") and ident not in state["couriers"]:
            fail("not_found", 404)

        if route == "order":
            at = self._as_of(query, state)
            if "as_of" in self._queries(query, ("as_of",)):
                return 200, order_as_of(state["orders"][ident], at)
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
            if not isinstance(body, dict) or set(body) not in (
                    {"restaurant_id", "dropoff", "price", "at"},
                    {"restaurant_id", "dropoff", "price", "at", "scheduled_for"}):
                fail()
            nonempty(body["restaurant_id"])
            if body["restaurant_id"] not in state["restaurants"]: fail()
            location(body["dropoff"])
            integer(body["price"], 1000, 100000)
            integer(body["at"])
            if "scheduled_for" in body:
                integer(body["scheduled_for"])
                if body["scheduled_for"] < body["at"] + state["restaurants"][body["restaurant_id"]]["prep_seconds"]:
                    fail()
        elif route == "report":
            named(body, ("event", "order_id", "at"))
            if body["event"] not in ("picked_up", "delivered") or type(body["event"]) is not str: fail()
            nonempty(body["order_id"])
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
        dirty_orders, dirty_couriers, dirty_pay = set(), set(), set()
        queues_changed = False
        ledger_entry = None
        try:
            if route == "report":
                previous = state["last_report_at"].get(ident)
                if previous is not None and body["at"] < previous:
                    fail("stale_time", 409)
                if body["event"] == "picked_up":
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
                order = {"order_id": order_id, "customer_id": actor_id,
                         "restaurant_id": body["restaurant_id"], "dropoff": copy.deepcopy(body["dropoff"]),
                         "price": body["price"], "status": "placed", "placed_at": at,
                         "ready_at": ready,
                         "promised_by": ready + travel(restaurant["location"], body["dropoff"], ready, working["traffic"]) + 900,
                         "scheduled_for": body.get("scheduled_for"),
                         "courier_id": None, "dispatched_at": None, "picked_up_at": None,
                         "delivered_at": None}
                working["orders"][order_id] = order
                fleet_size = len(working["couriers"])
                selector = small_fleet_exchange if 16 <= fleet_size <= 24 else choose
                choice = selector(working, order_id, at)
                if choice is None:
                    del working["orders"][order_id]
                    fail("no_capacity", 409)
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
                status, response = 201, {"order": public_order(working, order),
                                         "dispatches": issued, "routes": routes}
            elif route == "report":
                courier = working["couriers"][ident]
                if body["order_id"] not in courier["order_ids"]: fail("wrong_order", 409)
                expected_action = "pickup" if body["event"] == "picked_up" else "dropoff"
                first = courier["route"][0] if courier["route"] else None
                if first != {"order_id": body["order_id"], "action": expected_action}:
                    fail("wrong_state", 409)
                order = working["orders"][body["order_id"]]
                if body["event"] == "picked_up" and at < order["ready_at"]: fail("not_ready", 409)
                onboard = [oid for oid in courier["order_ids"]
                           if working["orders"][oid]["status"] == "picked_up"]
                if onboard:
                    destination = stop_location(working, first)
                    leg_blocks = blocks(courier["location"], destination)
                    share = 10 * leg_blocks // len(onboard)
                    for oid in onboard:
                        working["travel_pay"][oid] += share
                        dirty_pay.add(oid)
                assert working["queues"][ident][0] == first
                working["queues"][ident].pop(0)
                courier["route"].pop(0)
                queues_changed = True
                if body["event"] == "picked_up":
                    order.update(status="picked_up", picked_up_at=at)
                    courier["location"] = copy.deepcopy(working["restaurants"][order["restaurant_id"]]["location"])
                else:
                    order.update(status="delivered", delivered_at=at)
                    courier["location"] = copy.deepcopy(order["dropoff"])
                    courier["order_ids"].remove(body["order_id"])
                    courier["delivered_count"] += 1
                    ledger_entry = split(order, working["travel_pay"][body["order_id"]])
                    working["ledger"].append(ledger_entry)
                working["at"] = max(working["at"], at)
                working["last_report_at"][ident] = at
                reoptimize_after_report(working, ident, working["at"])
                queues_changed = repair_unheld_pair_after_report(working, ident,
                                                                   working["at"]) or queues_changed
                issued, routes = publish(working, working["at"], reporting_cid=ident)
                dirty_orders.add(body["order_id"])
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
            for item in routes:
                dirty_couriers.add(item["courier_id"])
            queues_changed = queues_changed or bool(issued)
        except ApiError as exc:
            status, response = error_response(exc)
        working["retry"][retry_id] = {"path": path, "body": signature,
                                      "status": status, "response": copy.deepcopy(response)}
        self.store.save_delta(working, dirty_orders, dirty_couriers, dirty_pay,
                              queues_changed,
                              ledger_entry, retry_id)
        return status, response
