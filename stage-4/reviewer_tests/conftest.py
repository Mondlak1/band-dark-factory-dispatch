"""Reviewer tests for Dispatch stage 1: shared helpers.

Run against a running service:  BASE_URL=http://127.0.0.1:8080 KICKOFF=<kickoff checkout> pytest -q
`KICKOFF` lets the day-level tests import the official simulator (`world.py`).
"""
from __future__ import annotations

import os
import pathlib
import sys
import uuid

import httpx
import pytest

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080").rstrip("/")
KICKOFF = pathlib.Path(os.environ.get(
    "KICKOFF", pathlib.Path(__file__).resolve().parents[3] / "kickoff"))
sys.path.insert(0, str(KICKOFF / "challenges/dispatch/test"))

OPS = "ops-tok"
R1 = {"restaurant_id": "r1", "location": {"x": 100, "y": 100}, "prep_seconds": 600}
R2 = {"restaurant_id": "r2", "location": {"x": 130, "y": 100}, "prep_seconds": 300}


def town(couriers=2, customers=2, capacity=None):
    body = {
        "restaurants": [dict(R1), dict(R2)],
        "couriers": [{"courier_id": f"c{i + 1}", "location": {"x": 90 - 10 * i, "y": 100},
                      "token": f"ctok{i + 1}"} for i in range(couriers)],
        "customers": [{"customer_id": f"u{i + 1}", "token": f"utok{i + 1}"}
                      for i in range(customers)],
        "ops_token": OPS,
    }
    if capacity is not None:
        for c in body["couriers"]:
            c["capacity"] = capacity
    return body


class Api:
    def __init__(self):
        self.c = httpx.Client(base_url=BASE, timeout=10)

    def req(self, method, path, token=None, body=None, key="auto", raw=None, params=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if key == "auto":
            key = uuid.uuid4().hex if method == "POST" else None
        if key is not None:
            headers["Idempotency-Key"] = key
        if raw is not None:
            headers["Content-Type"] = "application/json"
            return self.c.request(method, path, content=raw, headers=headers, params=params)
        return self.c.request(method, path, json=body, headers=headers, params=params)

    def post(self, path, token=None, body=None, key="auto", **kw):
        return self.req("POST", path, token, body, key, **kw)

    def get(self, path, token=None, **params):
        return self.req("GET", path, token, params=params or None, key=None)

    def reset(self, body):
        return self.c.post("/_test/reset", json=body)

    # domain helpers
    def order(self, at, rid="r1", x=110, y=100, price=8400, token="utok1", key="auto"):
        return self.post("/orders", token, {"restaurant_id": rid, "dropoff": {"x": x, "y": y},
                                            "price": price, "at": at}, key)

    def tick(self, at, key="auto"):
        return self.post("/ticks", OPS, {"at": at}, key)

    def report(self, cid, event, oid, at, key="auto", token=None):
        return self.post(f"/couriers/{cid}/reports", token or f"ctok{cid[1:]}",
                         {"event": event, "order_id": oid, "at": at}, key)


def err(resp, status, code):
    assert resp.status_code == status, (resp.status_code, resp.text[:300])
    body = resp.json()
    assert set(body) == {"error"}, body
    assert body["error"]["code"] == code, body
    assert isinstance(body["error"].get("message"), str), body


@pytest.fixture
def api():
    a = Api()
    yield a
    a.c.close()


@pytest.fixture
def t(api):
    """A reset small town."""
    r = api.reset(town())
    assert r.status_code == 204, r.text
    return api


@pytest.fixture
def dispatched(t):
    """Place one r1 order at 100 and get it dispatched (in the 201 or by ticks).
    Returns (order, courier_id, dispatched_at)."""
    def _d(at=100, **kw):
        r = t.order(at, **kw)
        if r.status_code == 409 and r.json().get("error", {}).get("code") == "no_capacity":
            pytest.skip("service refused the order (allowed by §6)")
        assert r.status_code == 201, r.text
        body = r.json()
        o = body["order"]
        if body["dispatches"]:
            d = body["dispatches"][0]
            assert d["order_id"] == o["order_id"]
            return o, d["courier_id"], at
        now = at
        while True:
            now = (now // 60 + 1) * 60
            assert now <= o["promised_by"] + 60
            ds = t.tick(now).json()["dispatches"]
            if ds:
                return o, ds[0]["courier_id"], now
    return _d
