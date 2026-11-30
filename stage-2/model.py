"""Exact arithmetic and contract validation for dispatch stage 2."""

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


def travel(a, b):
    return 20 * (abs(a["x"] - b["x"]) + abs(a["y"] - b["y"]))


def value(order, delivered_at=None):
    late = delivered_at - order["promised_by"]
    if late <= 0:
        return order["price"]
    if late <= 1800:
        return order["price"] * (1800 - late) // 1800
    return -(order["price"] // 2)


def split(order, pay):
    price = order["price"]
    r = price * 70 // 100
    c = min(600 + pay, price - r)
    return {"order_id": order["order_id"], "courier_id": order["courier_id"],
            "restaurant_id": order["restaurant_id"], "price": price,
            "restaurant": r, "courier": c, "platform": price-r-c}


def reset_state(body):
    named(body, ("restaurants", "couriers", "customers", "ops_token"))
    if any(not isinstance(body[k], list) for k in ("restaurants", "couriers", "customers")):
        fail()
    nonempty(body["ops_token"])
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
        if not isinstance(item, dict) or set(item) not in (
                {"courier_id", "location", "token"},
                {"courier_id", "location", "token", "capacity"}):
            fail()
        ident, token = nonempty(item["courier_id"]), nonempty(item["token"])
        if ident in ids or token in tokens: fail()
        ids.add(ident); tokens.add(token)
        location(item["location"])
        capacity = integer(item.get("capacity", 1), 1, 4)
        couriers[ident] = {"courier_id": ident, "status": "idle",
                           "location": copy.deepcopy(item["location"]), "order_id": None,
                           "delivered_count": 0, "capacity": capacity,
                           "order_ids": [], "route": []}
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
            "departed_at": {ident: None for ident in couriers}}
