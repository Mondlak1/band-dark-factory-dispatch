"""Reviewer day-level tests: generated days played by the official simulator, with the
service's own account audited during the day, replays mid-day, and state transfer mid-day."""
from __future__ import annotations

import pytest

import world as sim  # from KICKOFF/challenges/dispatch/test (see conftest)
from conftest import BASE


@pytest.fixture
def svc():
    http = sim.Http(BASE)
    yield http
    http.close()


@pytest.mark.parametrize("seed,orders,couriers", [(11, 200, 15), (12, 400, 6), (13, 600, 40)])
def test_day_audited_throughout_with_replays(svc, seed, orders, couriers):
    day = sim.make_day(seed, orders=orders, couriers=couriers, stage=2)
    w, steps = sim.World(day, svc, 2), 0
    while w.step():
        steps += 1
        if steps % 97 == 0:
            w.replay_last()
        if steps % 400 == 0:
            sim.audit(w)
    sim.audit(w)
    assert svc.slowest < sim.REQUEST_LIMIT


def test_state_transfer_mid_day(svc):
    day = sim.make_day(21, orders=400, couriers=20, stage=2)
    w, steps = sim.World(day, svc, 2), 0
    while w.step():
        steps += 1
        if steps in (300, 900):
            doc = svc.client.get("/_test/export", timeout=10)
            assert doc.status_code == 200
            doc = doc.json()
            svc.reset(sim.make_day(99, orders=10, couriers=3)["reset"])   # wipe
            r = svc.client.post("/_test/import", json=doc, timeout=10)
            assert r.status_code == 204, r.text
            w.replay_last()
            sim.audit(w)
    sim.audit(w)
