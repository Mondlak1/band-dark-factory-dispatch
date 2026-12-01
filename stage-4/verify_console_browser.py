"""Local Chrome DevTools check of the Stage 4 console, including screenshots.

Start a Stage 4 container on localhost:18090 and a local headless Chrome with
remote debugging on localhost:9223 first. Uses Windows Python's requests and
websockets packages; no remote browser or external assets are involved.
"""

import base64
import json
import os
from pathlib import Path
import time

import requests
from websockets.sync.client import connect


BASE = os.environ.get("STAGE4_CONSOLE_BASE", "http://127.0.0.1:18090")
DEBUG = os.environ.get("STAGE4_CONSOLE_DEBUG", "http://127.0.0.1:9223")
SCREENSHOTS = Path(__file__).resolve().parent / "screenshots"
SCREENSHOTS.mkdir(exist_ok=True)


class Page:
    def __init__(self):
        target = requests.put(DEBUG + "/json/new?" + BASE + "/console", timeout=5).json()
        self.socket = connect(target["webSocketDebuggerUrl"], origin="http://localhost")
        self.sequence = 0
        self.call("Page.enable")
        self.call("Runtime.enable")

    def call(self, method, **params):
        self.sequence += 1
        ident = self.sequence
        self.socket.send(json.dumps({"id": ident, "method": method, "params": params}))
        while True:
            answer = json.loads(self.socket.recv(timeout=10))
            if answer.get("id") == ident:
                if "error" in answer:
                    raise AssertionError(answer["error"])
                return answer["result"]

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", expression=expression,
                           returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise AssertionError(result["exceptionDetails"])
        return result["result"].get("value")

    def until(self, expression, attempts=60):
        for _ in range(attempts):
            if self.evaluate(expression):
                return
            time.sleep(0.1)
        raise AssertionError(f"condition did not become true: {expression}")

    def close(self):
        self.socket.close()


seed = {"restaurants": [{"restaurant_id": "r1", "location": {"x": 10, "y": 10},
                         "prep_seconds": 0}],
        "couriers": [{"courier_id": "c1", "location": {"x": 10, "y": 10},
                      "capacity": 2, "token": "courier-one",
                      "shift": {"start": 0, "end": 20000}},
                     {"courier_id": "c2", "location": {"x": 20, "y": 10},
                      "capacity": 1, "token": "courier-two"}],
        "customers": [{"customer_id": "u1", "token": "customer-one"}],
        "ops_token": "operations-token"}
assert requests.post(BASE + "/_test/reset", json=seed, timeout=10).status_code == 204
for index, x in enumerate((12, 14, 16)):
    answer = requests.post(BASE + "/orders", json={"restaurant_id": "r1",
                           "dropoff": {"x": x, "y": 10}, "price": 8400, "at": 100},
                           headers={"Authorization": "Bearer customer-one",
                                    "Idempotency-Key": f"console-{index}"},
                           timeout=1)
    assert answer.status_code == 201, answer.text

page = Page()
try:
    page.until("document.readyState === 'complete'")
    assert page.evaluate("document.querySelector('#day').hidden")
    assert page.evaluate("document.querySelectorAll('[data-testid=orders-status] option').length") == 6
    page.evaluate("document.querySelector('[data-testid=console-token]').value = 'wrong'; document.querySelector('[data-testid=console-open]').click()")
    page.until("!document.querySelector('[data-testid=console-error]').hidden")
    assert page.evaluate("document.querySelector('#day').hidden")
    page.evaluate("document.querySelector('[data-testid=console-token]').value = 'operations-token'; document.querySelector('[data-testid=console-open]').click()")
    page.until("!document.querySelector('#day').hidden")
    assert page.evaluate("document.querySelector('[data-testid=console-error]').hidden")
    assert page.evaluate("document.querySelector('[data-testid=summary-accepted]').textContent") == "3"
    assert page.evaluate("document.querySelector('[data-testid=summary-cancelled]').textContent") == "0"
    assert page.evaluate("document.querySelector('#summary-at-readable').textContent") == "00:01:40"
    assert page.evaluate("document.querySelector('#summary-value-readable').textContent") == "₪0.00"
    assert page.evaluate("document.querySelector('#last-updated').hidden") is False
    assert page.evaluate("document.querySelectorAll('[data-testid=couriers] > *').length") == 2
    assert page.evaluate("document.querySelector('[data-testid=courier-c1-shift]').textContent") == "0-20000"
    assert page.evaluate("document.querySelector('[data-testid=courier-c2-shift]').textContent") == ""
    assert page.evaluate("document.querySelectorAll('[data-testid=orders] > *').length") == 3
    page.evaluate("document.querySelector('[data-testid=courier-c1] details summary').click()")
    assert page.evaluate("document.querySelector('[data-testid=courier-c1] details').open")
    page.evaluate("document.querySelector('[data-testid=order-o00000001] details summary').click()")
    assert page.evaluate("document.querySelector('[data-testid=order-o00000001] details').open")

    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value='delivered'; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelector('#orders-empty').hidden === false")
    assert page.evaluate("document.querySelectorAll('[data-testid=orders] > *').length") == 0
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('#console-status').textContent.startsWith('Day loaded')")
    assert page.evaluate("document.querySelector('[data-testid=orders-status]').value") == "delivered"

    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value=''; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelectorAll('[data-testid=orders] > *').length === 3")

    future = requests.post(BASE + "/orders", json={"restaurant_id": "r1",
                           "dropoff": {"x": 12, "y": 10}, "price": 8400,
                           "at": 100, "scheduled_for": 5000},
                           headers={"Authorization": "Bearer customer-one",
                                    "Idempotency-Key": "console-future"}, timeout=1)
    assert future.status_code == 201, future.text
    cancelled_id = future.json()["order"]["order_id"]
    cancelled = requests.post(BASE + "/orders/" + cancelled_id + "/cancel",
                              json={"at": 100},
                              headers={"Authorization": "Bearer customer-one",
                                       "Idempotency-Key": "console-cancel"}, timeout=1)
    assert cancelled.status_code == 200, cancelled.text
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('[data-testid=summary-cancelled]').textContent === '1'")
    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value='cancelled'; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelectorAll('[data-testid=orders] > *').length === 1")
    assert page.evaluate("document.querySelector('[data-testid=order-" + cancelled_id + "-status]').textContent") == "cancelled"
    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value=''; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelectorAll('[data-testid=orders] > *').length === 4")

    for width, height in ((390, 820), (820, 1000), (1440, 1000)):
        page.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                  deviceScaleFactor=1, mobile=False)
        time.sleep(0.2)
        metrics = page.evaluate("({width:innerWidth, scroll:document.documentElement.scrollWidth, body:document.body.scrollWidth})")
        assert metrics["width"] == width and metrics["scroll"] <= width and metrics["body"] <= width, metrics
        png = base64.b64decode(page.call("Page.captureScreenshot", format="png",
                                         captureBeyondViewport=True)["data"])
        path = SCREENSHOTS / f"console-{width}.png"
        path.write_bytes(png)
        print(json.dumps({"width": width, "scroll_width": metrics["scroll"],
                          "screenshot": str(path), "bytes": len(png)}), flush=True)

    tick = requests.post(BASE + "/ticks", json={"at": 200},
                         headers={"Authorization": "Bearer operations-token",
                                  "Idempotency-Key": "console-auto-refresh"}, timeout=1)
    assert tick.status_code == 200, tick.text
    page.until("document.querySelector('[data-testid=summary-at]').textContent === '200'", attempts=200)

    many_seed = dict(seed, couriers=[{"courier_id": f"c{i}",
                                     "location": {"x": 10, "y": 10}, "token": f"courier-{i}"}
                                    for i in range(55)])
    assert requests.post(BASE + "/_test/reset", json=many_seed, timeout=10).status_code == 204
    last_id = None
    for index in range(55):
        answer = requests.post(BASE + "/orders", json={"restaurant_id": "r1",
                               "dropoff": {"x": 11, "y": 10}, "price": 8400, "at": 100},
                               headers={"Authorization": "Bearer customer-one",
                                        "Idempotency-Key": f"many-{index}"}, timeout=1)
        assert answer.status_code == 201, (index, answer.text)
        last_id = answer.json()["order"]["order_id"]
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('[data-testid=summary-accepted]').textContent === '55'")
    assert page.evaluate("document.querySelectorAll('[data-testid=orders] > *').length") == 50
    assert page.evaluate("document.querySelector('#orders-more').hidden") is False
    page.evaluate("document.querySelector('#order-lookup').value = '" + last_id + "'; document.querySelector('#lookup-open').click()")
    page.until("document.querySelector('#lookup-result').textContent.includes('" + last_id + "')")
    assert page.evaluate("document.querySelector('#lookup-result details').open")

    page.call("Network.enable")
    page.call("Network.emulateNetworkConditions", offline=True, latency=0,
              downloadThroughput=0, uploadThroughput=0)
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('#console-status').textContent.startsWith('Could not read')")
    assert page.evaluate("document.querySelector('[data-testid=console-error]').hidden")
    print(json.dumps({"auth_error": "pass", "filter_refresh": "pass",
                      "details": "pass", "lookup_beyond_50": last_id,
                      "automatic_refresh": "pass", "readable_copies": "pass",
                      "network_error": "pass", "overflow": "none"}))
finally:
    page.close()
