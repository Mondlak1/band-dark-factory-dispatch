"""HTTP-independent operations, ordering, idempotency and state transitions."""

import copy
import hashlib
import hmac
import json
from urllib.parse import parse_qs, unquote

from model import ApiError, fail, integer, location, named, nonempty, reset_state, split, value
from policy import exchange_choose as choose, dispatch

EXPORT_KEY = b"dispatch-stage-1-export-v1"
STATUSES = {"placed", "dispatched", "picked_up", "delivered"}


def error_response(exc):
    return exc.status, {"error": {"code": exc.code, "message": exc.code.replace("_", " ")}}


class Service:
    def __init__(self, store):
        self.store = store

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

    def handle(self, method, path, query, token, raw, key):
        """Return (status, JSON body or None). Caller serializes after this method."""
        state = self.store.state
        if method == "GET" and path == "/health":
            return 200, {"status": "ok"}
        if path == "/_test/export" and method == "GET":
            payload = copy.deepcopy(state)
            canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            signature = hmac.new(EXPORT_KEY, canonical.encode(), hashlib.sha256).hexdigest()
            return 200, {"format": "dispatch-stage-1-v1", "state": payload, "signature": signature}
        if path == "/_test/reset" and method == "POST":
            body = self._parse(raw)
            new_state = reset_state(body)
            self.store.save(new_state)
            return 204, None
        if path == "/_test/import" and method == "POST":
            body = self._parse(raw)
            if not isinstance(body, dict) or set(body) != {"format", "state", "signature"} or body["format"] != "dispatch-stage-1-v1" or not isinstance(body["state"], dict) or not isinstance(body["signature"], str):
                fail()
            canonical = json.dumps(body["state"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            signature = hmac.new(EXPORT_KEY, canonical.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(body["signature"], signature): fail()
            self.store.save(copy.deepcopy(body["state"]))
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

        if route == "order": return 200, copy.deepcopy(state["orders"][ident])
        if route == "courier": return 200, copy.deepcopy(state["couriers"][ident])
        if route == "summary":
            result = {"at": state["at"], "accepted": len(state["orders"]),
                      "delivered": len(state["ledger"]), "value": 0,
                      "restaurant_total": 0, "courier_total": 0, "platform_total": 0}
            for order in state["orders"].values():
                if order["delivered_at"] is not None:
                    result["value"] += value(order, order["delivered_at"])
                elif state["at"] > order["promised_by"] + 1800:
                    result["value"] -= order["price"] // 2
            for entry in state["ledger"]:
                for field in ("restaurant", "courier", "platform"):
                    result[field + "_total"] += entry[field]
            return 200, result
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
            return 200, {"orders": copy.deepcopy(page), "has_more": more}
        if route == "ledger":
            params = self._queries(query, ("limit", "after"))
            entries = state["ledger"]
            index = {o["order_id"]: i for i, o in enumerate(entries)}
            page, more = self._page(entries, params, index)
            return 200, {"entries": copy.deepcopy(page), "has_more": more}

        body = self._parse(raw)
        if route == "place":
            named(body, ("restaurant_id", "dropoff", "price", "at"))
            nonempty(body["restaurant_id"])
            if body["restaurant_id"] not in state["restaurants"]: fail()
            location(body["dropoff"])
            integer(body["price"], 1000, 100000)
            integer(body["at"])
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
        dirty_orders, dirty_couriers = set(), set()
        queues_changed = False
        ledger_entry = None
        try:
            if body["at"] < state["at"]: fail("stale_time", 409)
            at = body["at"]
            if route == "place":
                restaurant = working["restaurants"][body["restaurant_id"]]
                from model import travel
                order_id = f"o{working['next_id']:08d}"
                ready = at + restaurant["prep_seconds"]
                order = {"order_id": order_id, "customer_id": actor_id,
                         "restaurant_id": body["restaurant_id"], "dropoff": copy.deepcopy(body["dropoff"]),
                         "price": body["price"], "status": "placed", "placed_at": at,
                         "ready_at": ready, "promised_by": ready + travel(restaurant["location"], body["dropoff"]) + 900,
                         "courier_id": None, "dispatched_at": None, "picked_up_at": None,
                         "delivered_at": None}
                working["orders"][order_id] = order
                choice = choose(working, order_id, at)
                if choice is None:
                    del working["orders"][order_id]
                    fail("no_capacity", 409)
                cid, pos = choice
                working["queues"][cid].insert(pos, order_id)
                queues_changed = True
                working["next_id"] += 1
                working["at"] = at
                issued = dispatch(working, at)
                dirty_orders.add(order_id)
                status, response = 201, {"order": copy.deepcopy(order), "dispatches": issued}
            elif route == "report":
                courier = working["couriers"][ident]
                if courier["order_id"] != body["order_id"]: fail("wrong_order", 409)
                needed = "to_pickup" if body["event"] == "picked_up" else "to_dropoff"
                if courier["status"] != needed: fail("wrong_state", 409)
                order = working["orders"][body["order_id"]]
                if body["event"] == "picked_up" and at < order["ready_at"]: fail("not_ready", 409)
                if body["event"] == "picked_up":
                    order.update(status="picked_up", picked_up_at=at)
                    courier.update(status="to_dropoff", location=copy.deepcopy(working["restaurants"][order["restaurant_id"]]["location"]))
                else:
                    order.update(status="delivered", delivered_at=at)
                    courier.update(status="idle", location=copy.deepcopy(order["dropoff"]),
                                   order_id=None, delivered_count=courier["delivered_count"]+1)
                    ledger_entry = split(order, working["restaurants"][order["restaurant_id"]])
                    working["ledger"].append(ledger_entry)
                working["at"] = at
                issued = dispatch(working, at)
                dirty_orders.add(body["order_id"])
                dirty_couriers.add(ident)
                status, response = 200, {"courier": copy.deepcopy(courier), "dispatches": issued}
            else:
                working["at"] = at
                status, response = 200, {"dispatches": dispatch(working, at)}
                issued = response["dispatches"]
            for item in issued:
                dirty_orders.add(item["order_id"])
                dirty_couriers.add(item["courier_id"])
            queues_changed = queues_changed or bool(issued)
        except ApiError as exc:
            status, response = error_response(exc)
        working["retry"][retry_id] = {"path": path, "body": signature,
                                      "status": status, "response": copy.deepcopy(response)}
        self.store.save_delta(working, dirty_orders, dirty_couriers, queues_changed,
                              ledger_entry, retry_id)
        return status, response
