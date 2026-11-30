"""Local Chrome DevTools check of the Stage 2 console, including screenshots.

Start a Stage 2 container on localhost:18090 and a local headless Chrome with
remote debugging on localhost:9223 first. Uses Windows Python's requests and
websockets packages; no remote browser or external assets are involved.
"""

import base64
import json
from pathlib import Path
import time

import requests
from websockets.sync.client import connect


BASE = "http://127.0.0.1:18090"
DEBUG = "http://127.0.0.1:9223"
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

    def until(self, expression):
        for _ in range(60):
            if self.evaluate(expression):
                return
            time.sleep(0.1)
        raise AssertionError(f"condition did not become true: {expression}")

    def close(self):
        self.socket.close()


seed = {"restaurants": [{"restaurant_id": "r1", "location": {"x": 10, "y": 10},
                         "prep_seconds": 0}],
        "couriers": [{"courier_id": "c1", "location": {"x": 10, "y": 10},
                      "capacity": 2, "token": "courier-one"},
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
    assert page.evaluate("document.querySelectorAll('[data-testid=orders-status] option').length") == 5
    page.evaluate("document.querySelector('[data-testid=console-token]').value = 'wrong'; document.querySelector('[data-testid=console-open]').click()")
    page.until("!document.querySelector('[data-testid=console-error]').hidden")
    assert page.evaluate("document.querySelector('#day').hidden")
    page.evaluate("document.querySelector('[data-testid=console-token]').value = 'operations-token'; document.querySelector('[data-testid=console-open]').click()")
    page.until("!document.querySelector('#day').hidden")
    assert page.evaluate("document.querySelector('[data-testid=console-error]').hidden")
    assert page.evaluate("document.querySelector('[data-testid=summary-accepted]').textContent") == "3"
    assert page.evaluate("document.querySelectorAll('[data-testid=couriers] > *').length") == 2
    assert page.evaluate("document.querySelectorAll('[data-testid=orders] > *').length") == 3

    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value='delivered'; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelector('#orders-empty').hidden === false")
    assert page.evaluate("document.querySelectorAll('[data-testid=orders] > *').length") == 0
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('#console-status').textContent.startsWith('Day loaded')")
    assert page.evaluate("document.querySelector('[data-testid=orders-status]').value") == "delivered"

    page.evaluate("(() => { let s=document.querySelector('[data-testid=orders-status]'); s.value=''; s.dispatchEvent(new Event('change',{bubbles:true})) })()")
    page.until("document.querySelectorAll('[data-testid=orders] > *').length === 3")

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

    page.call("Network.enable")
    page.call("Network.emulateNetworkConditions", offline=True, latency=0,
              downloadThroughput=0, uploadThroughput=0)
    page.evaluate("document.querySelector('[data-testid=console-refresh]').click()")
    page.until("document.querySelector('#console-status').textContent.startsWith('Could not read')")
    assert page.evaluate("document.querySelector('[data-testid=console-error]').hidden")
    print(json.dumps({"auth_error": "pass", "filter_refresh": "pass",
                      "network_error": "pass", "overflow": "none"}))
finally:
    page.close()
