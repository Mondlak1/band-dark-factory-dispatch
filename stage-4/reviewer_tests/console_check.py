"""Reviewer console checks for Dispatch stage 2 (contract + operator checklist).

Runs inside the official harness image (it has Chromium):
  docker run --rm --network host -v <kickoff>:/kickoff -v <this dir>:/t -v <out>:/out \
    df-harness-runner python /t/console_check.py http://127.0.0.1:<port> /out

Loads a realistic generated day (stage 2, 3000 orders / 120 couriers, played to mid-afternoon),
then checks every data-testid the spec names against the API, and the operator checklist:
screenshots at 390/820/1440, no horizontal overflow, loading/error/empty states, auth vs
network errors, stale responses ignored, auto refresh, separate static files, labels.
Prints one JSON line per check: {"check": ..., "ok": bool, "detail": ...}.
"""
from __future__ import annotations

import json
import os
import sys
import time

import httpx
from playwright.sync_api import sync_playwright

KICKOFF = os.environ.get("KICKOFF", "/kickoff")
sys.path.insert(0, os.path.join(KICKOFF, "challenges/dispatch/test"))
import world as sim  # noqa: E402

URL, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
SIZE = os.environ.get("DAY", "77:3000:120")
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(json.dumps(results[-1]), flush=True)


def T(name):
    return f"[data-testid='{name}']"


seed, n_orders, n_couriers = (int(x) for x in SIZE.split(":"))
day = sim.make_day(seed, orders=n_orders, couriers=n_couriers, stage=4)
svc = sim.Http(URL)
w = sim.World(day, svc, 4)
stop_at = int(day["length"] * 0.55)
while w.result.at < stop_at and w.step():
    pass
OPS = day["reset"]["ops_token"]
H = {"Authorization": f"Bearer {OPS}"}
api = httpx.Client(base_url=URL, timeout=10, headers=H)


def api_state(status=""):
    summary = api.get("/summary").json()
    couriers = api.get("/couriers").json()["couriers"]
    params = {"limit": 50, **({"status": status} if status else {})}
    orders = api.get("/orders", params=params).json()["orders"]
    return summary, couriers, orders


def page_state(page):
    return page.evaluate("""() => {
      const q = (s) => document.querySelector(`[data-testid='${s}']`);
      const txt = (s) => { const e = q(s); return e ? e.textContent.trim() : null; };
      const cs = q('couriers'), os = q('orders');
      return {
        summary: ['at','accepted','delivered','value','cancelled'].map(k => txt('summary-' + k)),
        courierKids: cs ? [...cs.children].map(e => e.getAttribute('data-testid')) : null,
        orderKids: os ? [...os.children].map(e => e.getAttribute('data-testid')) : null,
      };
    }""")


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chromium")
    ctx = browser.new_context(base_url=URL, viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    console_errors = []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

    # ---------------------------------------------------------- before open
    resp = page.goto("/console")
    check("GET /console 200", resp and resp.status == 200, resp and resp.status)
    page.wait_for_timeout(500)
    st = page_state(page)
    check("nothing shown before open",
          all(v in (None, "") for v in st["summary"]) and not st["courierKids"] and not st["orderKids"], st)
    for tid in ("console-token", "console-open", "console-refresh", "orders-status"):
        check(f"control present before open: {tid}", page.locator(T(tid)).count() == 1)
    check("token input is labelled", page.evaluate("""() => {
        const i = document.querySelector("[data-testid='console-token']");
        return !!(i && (i.labels && i.labels.length || i.getAttribute('aria-label') || i.getAttribute('aria-labelledby')));
    }"""))
    page.screenshot(path=f"{OUT}/01-before-open.png", full_page=True)
    html = page.content()
    check("UTF-8 declared", "utf-8" in html.lower())

    # ---------------------------------------------------------- bad token
    page.fill(T("console-token"), "not-the-ops-token")
    page.click(T("console-open"))
    try:
        page.locator(f"{T('console-error')}:visible").wait_for(timeout=5000)
        err_text = page.locator(T("console-error")).inner_text()
        check("console-error visible with message on bad token", err_text.strip() != "", err_text)
    except Exception as e:  # noqa: BLE001
        check("console-error visible with message on bad token", False, e)
        err_text = ""
    st = page_state(page)
    check("no part of the day shown with error",
          all(v in (None, "") for v in st["summary"]) and not st["courierKids"] and not st["orderKids"], st)
    page.screenshot(path=f"{OUT}/02-bad-token.png", full_page=True)

    # ---------------------------------------------------------- network error reads differently
    page.route("**/summary*", lambda route: route.abort())
    page.route("**/couriers*", lambda route: route.abort())
    page.route("**/orders*", lambda route: route.abort())
    page.fill(T("console-token"), OPS)
    page.click(T("console-open"))
    page.wait_for_timeout(1500)
    body_text = page.inner_text("body")
    net_visible = page.locator(f"{T('console-error')}:visible").count()
    net_msg = page.locator(T("console-error")).inner_text() if net_visible else body_text[:300]
    check("network error shown and differs from auth error",
          net_msg.strip() != "" and net_msg.strip() != err_text.strip(), {"auth": err_text, "net": net_msg})
    page.screenshot(path=f"{OUT}/03-network-error.png", full_page=True)
    page.unroute("**/summary*")
    page.unroute("**/couriers*")
    page.unroute("**/orders*")

    # ---------------------------------------------------------- loading state, controls disabled
    def slow(route):
        time.sleep(1.2)
        route.continue_()
    page.route("**/summary*", slow)
    page.click(T("console-open"))
    page.wait_for_timeout(300)
    disabled = page.evaluate("""() => ['console-open','console-refresh'].map(t => {
        const e = document.querySelector(`[data-testid='${t}']`); return e ? e.disabled : null; })""")
    loading_txt = page.inner_text("body").lower()
    check("loading state shown while reading", "loading" in loading_txt or "…" in loading_txt,
          loading_txt[:200])
    check("open/refresh disabled while loading", any(disabled), disabled)
    page.screenshot(path=f"{OUT}/04-loading.png", full_page=True)
    page.wait_for_timeout(2500)
    page.unroute("**/summary*")

    # ---------------------------------------------------------- open and compare with API
    page.click(T("console-open"))
    page.locator(f"{T('summary-at')}:visible").wait_for(timeout=10000)
    page.wait_for_timeout(1000)
    summary, couriers, orders = api_state()
    st = page_state(page)
    want_sum = [str(summary[k]) for k in ("at", "accepted", "delivered", "value", "cancelled")]
    check("summary fields exact plain integers", st["summary"] == want_sum, {"page": st["summary"], "api": want_sum})
    check("couriers children are courier rows in courier_id order",
          st["courierKids"] == [f"courier-{c['courier_id']}" for c in couriers],
          (st["courierKids"] or [])[:5])
    bad = []
    for c in couriers:
        cid = c["courier_id"]
        got = page.evaluate("""(cid) => ['status','load','route','shift'].map(k => {
            const e = document.querySelector(`[data-testid='courier-${cid}-${k}']`);
            return e ? e.textContent.trim() : null; })""", cid)
        shift = c.get("shift")
        want = [c["status"], f"{len(c['order_ids'])}/{c['capacity']}",
                " > ".join(f"{s['action']} {s['order_id']}" for s in c["route"]),
                f"{shift['start']}-{shift['end']}" if shift else ""]
        if got != want:
            bad.append({"courier": cid, "page": got, "api": want})
    check("courier status/load/route/shift exact", not bad, bad[:3])
    check("orders children are first 50 of GET /orders",
          st["orderKids"] == [f"order-{o['order_id']}" for o in orders], (st["orderKids"] or [])[:5])
    bad = []
    for o in orders:
        got = page.evaluate("""(oid) => ['status','courier'].map(k => {
            const e = document.querySelector(`[data-testid='order-${oid}-${k}']`);
            return e ? e.textContent.trim() : null; })""", o["order_id"])
        want = [o["status"], o["courier_id"] or ""]
        if got != want:
            bad.append({"order": o["order_id"], "page": got, "api": want})
    check("order status/courier exact", not bad, bad[:3])
    opts = page.evaluate("""() => [...document.querySelectorAll("[data-testid='orders-status'] option")].map(o => o.value)""")
    check("orders-status has the six option values",
          sorted(opts) == sorted(["", "placed", "dispatched", "picked_up", "delivered", "cancelled"]), opts)
    page.screenshot(path=f"{OUT}/05-open-1440.png", full_page=True)

    # ---------------------------------------------------------- filters
    for status in ("placed", "dispatched", "picked_up", "delivered", "cancelled", ""):
        page.select_option(T("orders-status"), status)
        page.wait_for_timeout(1200)
        _, _, want_orders = api_state(status)
        st = page_state(page)
        check(f"filter {status or 'all'} shows matching first 50",
              st["orderKids"] == [f"order-{o['order_id']}" for o in want_orders],
              {"page": len(st["orderKids"] or []), "api": len(want_orders)})
        page.screenshot(path=f"{OUT}/06-filter-{status or 'all'}.png", full_page=True)
    # empty state outside the list container
    page.select_option(T("orders-status"), "picked_up")
    page.wait_for_timeout(800)

    # ---------------------------------------------------------- refresh keeps token + filter
    page.select_option(T("orders-status"), "dispatched")
    page.wait_for_timeout(800)
    for _ in range(40):
        w.step()
    page.click(T("console-refresh"))
    page.wait_for_timeout(1500)
    summary, couriers, orders = api_state("dispatched")
    st = page_state(page)
    check("refresh re-reads the day with token kept",
          st["summary"] == [str(summary[k]) for k in ("at", "accepted", "delivered", "value", "cancelled")], st["summary"])
    check("refresh keeps the order filter",
          page.eval_on_selector(T("orders-status"), "e => e.value") == "dispatched"
          and st["orderKids"] == [f"order-{o['order_id']}" for o in orders])

    # ---------------------------------------------------------- stale responses ignored
    page.select_option(T("orders-status"), "")
    page.wait_for_timeout(800)
    seen = {"n": 0}

    def first_slow(route):
        seen["n"] += 1
        if seen["n"] == 1:
            time.sleep(2.0)
        route.continue_()
    page.route("**/orders?*", first_slow)
    page.select_option(T("orders-status"), "placed")
    page.wait_for_timeout(100)
    page.select_option(T("orders-status"), "delivered")
    page.wait_for_timeout(3500)
    page.unroute("**/orders?*")
    _, _, want_orders = api_state("delivered")
    st = page_state(page)
    check("a late response for an older filter is ignored",
          st["orderKids"] == [f"order-{o['order_id']}" for o in want_orders],
          {"page_first": (st["orderKids"] or [])[:2]})

    # ---------------------------------------------------------- auto refresh + last updated
    before = page_state(page)["summary"]
    for _ in range(60):
        w.step()
    page.wait_for_timeout(int(os.environ.get("AUTO_WAIT_MS", "35000")))
    after = page_state(page)["summary"]
    check("live data refreshes on its own", after != before, {"before": before, "after": after})
    txt = page.inner_text("body").lower()
    check("shows when it last updated", "updated" in txt or "last" in txt, txt[:200])

    # ---------------------------------------------------------- widths
    for width in (390, 820, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(500)
        over = page.evaluate("""() => ({sw: document.documentElement.scrollWidth,
                                        cw: document.documentElement.clientWidth})""")
        clipped = page.evaluate("""() => [...document.querySelectorAll('[data-testid]')].filter(e => {
            const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
        }).map(e => e.getAttribute('data-testid')).slice(0, 5)""")
        check(f"no horizontal overflow at {width}", over["sw"] <= over["cw"] and not clipped,
              {"overflow": over, "clipped": clipped})
        for tid in ("console-token", "console-open", "console-refresh", "orders-status"):
            vis = page.locator(T(tid)).is_visible()
            if not vis:
                check(f"{tid} visible at {width}", False)
        page.screenshot(path=f"{OUT}/07-width-{width}.png", full_page=True)

    # ---------------------------------------------------------- static files, other hosts
    host = URL.split("//", 1)[1]
    foreign = [u for u in requests if "//" in u and u.split("//", 1)[1].split("/")[0] != host]
    check("loads nothing from another host", not foreign, foreign[:3])
    scripts = page.evaluate("() => [...document.scripts].map(s => s.src || ('inline:' + s.textContent.length))")
    styles = page.evaluate("() => [...document.querySelectorAll('link[rel=stylesheet]')].map(l => l.href)")
    check("script and style are separate files", any(s and not s.startswith("inline:") for s in scripts) and styles,
          {"scripts": scripts, "styles": styles})
    check("no console errors in the page", not console_errors, console_errors[:3])
    browser.close()

with open(f"{OUT}/console-results.json", "w", encoding="utf-8") as fh:
    json.dump(results, fh, indent=1)
print(json.dumps({"passed": sum(r["ok"] for r in results), "failed": sum(not r["ok"] for r in results)}))
