"""Exact arithmetic and contract validation for dispatch stage 4."""

import copy


class ApiError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def fail(code="validation_failed", status=422):
    raise ApiError(status, code)


def integer(value, low=0, high=None):
    if type(value) is not int or value < low or (high is not None and value > high):
        fail()
    return value


def named(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        fail()
    return value


def nonempty(value):
    if not isinstance(value, str) or not value:
        fail()
    return value


def location(value):
    named(value, ("x", "y"))
    integer(value["x"], 0, 399)
    integer(value["y"], 0, 399)
    return value


def blocks(a, b):
    return abs(a["x"] - b["x"]) + abs(a["y"] - b["y"])


def rate(traffic, at):
    result = traffic[0]["seconds_per_block"]
    for entry in traffic[1:]:
        if entry["from"] > at:
            break
        result = entry["seconds_per_block"]
    return result


def travel(a, b, at=0, traffic=None):
    return blocks(a, b) * (rate(traffic, at) if traffic else 20)


def on_shift(courier, at):
    shift = courier["shift"]
    return shift is None or shift["start"] <= at < shift["end"]


def value(order, delivered_at=None):
    late = delivered_at - order["promised_by"]
    if late <= 0:
        return order["price"]
    if late <= 1800:
        return order["price"] * (1800 - late) // 1800
    return -(order["price"] // 2)


def split(order, pay):
    price = order["price"]
    restaurants = price * 70 // 100
    second = restaurants // 2 if order["second_restaurant_id"] is not None else 0
    first = restaurants - second
    c = min(600 + pay, price - restaurants)
    return {"order_id": order["order_id"], "courier_id": order["courier_id"],
            "restaurant_id": order["restaurant_id"], "price": price,
            "restaurant": first, "second_restaurant_id": order["second_restaurant_id"],
            "second_restaurant": second, "courier": c,
            "platform": price-restaurants-c}


def reset_state(body):
    if not isinstance(body, dict) or set(body) not in (
            {"restaurants", "couriers", "customers", "ops_token"},
            {"restaurants", "couriers", "customers", "ops_token", "traffic"}):
        fail()
    if any(not isinstance(body[k], list) for k in ("restaurants", "couriers", "customers")):
        fail()
    nonempty(body["ops_token"])
    traffic = body.get("traffic", [{"from": 0, "seconds_per_block": 20}])
    if not isinstance(traffic, list) or not traffic:
        fail()
    previous = -1
    for entry in traffic:
        named(entry, ("from", "seconds_per_block"))
        start = integer(entry["from"])
        integer(entry["seconds_per_block"], 5, 120)
        if start <= previous or previous == -1 and start != 0:
            fail()
        previous = start
    ids, tokens = set(), {body["ops_token"]}
    restaurants, couriers, customers = {}, {}, {}
    for item in body["restaurants"]:
        named(item, ("restaurant_id", "location", "prep_seconds"))
        ident = nonempty(item["restaurant_id"])
        if ident in ids: fail()
        ids.add(ident)
        location(item["location"])
        integer(item["prep_seconds"])
        restaurants[ident] = copy.deepcopy(item)
    for item in body["couriers"]:
        if not isinstance(item, dict) or not {"courier_id", "location", "token"} <= set(item) \
                or set(item) - {"courier_id", "location", "token", "capacity", "shift"}:
            fail()
        ident, token = nonempty(item["courier_id"]), nonempty(item["token"])
        if ident in ids or token in tokens: fail()
        ids.add(ident); tokens.add(token)
        location(item["location"])
        capacity = integer(item.get("capacity", 1), 1, 4)
        shift = item.get("shift")
        if "shift" in item and shift is None:
            fail()
        if shift is not None:
            named(shift, ("start", "end"))
            integer(shift["start"])
            integer(shift["end"])
            if shift["start"] >= shift["end"]:
                fail()
        couriers[ident] = {"courier_id": ident, "status": "idle",
                           "location": copy.deepcopy(item["location"]), "order_id": None,
                           "delivered_count": 0, "capacity": capacity,
                           "order_ids": [], "route": [], "shift": copy.deepcopy(shift),
                           "offline": False}
    for item in body["customers"]:
        named(item, ("customer_id", "token"))
        ident, token = nonempty(item["customer_id"]), nonempty(item["token"])
        if ident in ids or token in tokens: fail()
        ids.add(ident); tokens.add(token)
        customers[ident] = copy.deepcopy(item)
    return {"seed": copy.deepcopy(body), "restaurants": restaurants,
            "couriers": couriers, "customers": customers, "orders": {}, "ledger": [],
            "queues": {ident: [] for ident in couriers}, "retry": {}, "at": 0,
            "next_id": 1, "travel_pay": {},
            "departed_at": {ident: None for ident in couriers},
            "last_report_at": {ident: None for ident in couriers},
            "last_report": {ident: None for ident in couriers},
            "dispatch_history": {},
            "traffic": copy.deepcopy(traffic)}
