"""Console extras: loading state with a non-blocking fetch delay, order lookup beyond the first
50, row detail panels, readable copies. Usage (harness image): python console_extra.py URL OUT"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

KICKOFF = os.environ.get("KICKOFF", "/kickoff")
sys.path.insert(0, os.path.join(KICKOFF, "challenges/dispatch/test"))
import world as sim  # noqa: E402

URL, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
day = sim.make_day(78, orders=800, couriers=30, stage=3)
w = sim.World(day, sim.Http(URL), 3)
while w.result.at < 20000 and w.step():
    pass
OPS = day["reset"]["ops_token"]
T = lambda n: f"[data-testid='{n}']"  # noqa: E731
out = []


def check(name, ok, detail=""):
    out.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(json.dumps(out[-1]), flush=True)


with sync_playwright() as p:
    b = p.chromium.launch(channel="chromium")
    page = b.new_page(base_url=URL, viewport={"width": 1440, "height": 900})
    page.goto("/console")
    page.evaluate("""() => { const f = window.fetch; window.__delay = 0;
        window.fetch = async (...a) => { if (window.__delay) await new Promise(r => setTimeout(r, window.__delay)); return f(...a); }; }""")
    page.fill(T("console-token"), OPS)
    page.evaluate("() => { window.__delay = 1500; }")
    page.click(T("console-open"))
    page.wait_for_timeout(400)
    st = page.evaluate("""() => ({status: document.querySelector('#console-status').textContent,
        open: document.querySelector("[data-testid='console-open']").disabled,
        refresh: document.querySelector("[data-testid='console-refresh']").disabled,
        filter: document.querySelector("[data-testid='orders-status']").disabled})""")
    check("loading message while reading", "loading" in st["status"].lower(), st)
    check("controls disabled while loading", st["open"] and st["refresh"] and st["filter"], st)
    page.screenshot(path=f"{OUT}/10-loading.png")
    page.wait_for_timeout(2500)
    page.evaluate("() => { window.__delay = 0; }")
    page.locator(f"{T('summary-at')}:visible").wait_for()
    readable = page.evaluate("""() => [document.querySelector('#summary-at-readable').textContent,
        document.querySelector('#summary-value-readable').textContent,
        document.querySelector("[data-testid='summary-at']").textContent,
        document.querySelector("[data-testid='summary-value']").textContent]""")
    check("readable time/money in separate elements; testids exact integers",
          ":" in readable[0] and "₪" in readable[1] and readable[2].isdigit()
          and readable[3].lstrip("-").isdigit(), readable)
    upd = page.locator("#last-updated").inner_text()
    check("last-updated shown", "updated" in upd.lower(), upd)
    # row detail
    first_order = page.locator(f"{T('orders')} > *").first
    first_order.locator("summary").click()
    page.wait_for_timeout(300)
    det = first_order.locator("dl").inner_text()
    check("order row opens to detail", "Promised by" in det, det[:200])
    first_courier = page.locator(f"{T('couriers')} > *").first
    first_courier.locator("summary").click()
    det = first_courier.locator("dl").inner_text()
    check("courier row opens to detail", "Location" in det, det[:200])
    page.screenshot(path=f"{OUT}/11-details.png")
    # lookup beyond 50
    ids = sorted(o for o in w.ids.values())
    target = ids[min(len(ids) - 1, 120)]
    page.fill("#order-lookup", target)
    page.click("#lookup-open")
    page.wait_for_timeout(1000)
    res = page.locator("#lookup-result").inner_text()
    check("lookup reaches an order beyond the first 50", target in res, res[:200])
    kids = page.evaluate("() => [...document.querySelector(\"[data-testid='orders']\").children].length")
    check("orders container still holds only the first 50 rows", kids <= 50, kids)
    page.fill("#order-lookup", "o99999999")
    page.click("#lookup-open")
    page.wait_for_timeout(800)
    check("lookup of unknown id reads clearly", page.locator("#lookup-error").is_visible(),
          page.locator("#lookup-error").inner_text())
    page.screenshot(path=f"{OUT}/12-lookup.png")
    for width in (390, 820):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(300)
        sw = page.evaluate("() => document.documentElement.scrollWidth")
        check(f"no overflow with details+lookup at {width}", sw <= width, sw)
        page.screenshot(path=f"{OUT}/13-details-{width}.png")
    b.close()
print(json.dumps({"passed": sum(r["ok"] for r in out), "failed": sum(not r["ok"] for r in out)}))
