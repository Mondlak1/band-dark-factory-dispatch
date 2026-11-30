"""Five fresh cold starts and one SIGKILL restart against a built image.

Usage: python verify_docker.py dispatch-stage-2-image
"""

import json
from concurrent.futures import ThreadPoolExecutor
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def call(port, method, path, body=None, token=None, key=None):
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                     headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def wait_ready(port):
    began = time.monotonic()
    while time.monotonic() - began < 60:
        try:
            if call(port, "GET", "/health")[0] == 200:
                return round(time.monotonic() - began, 3)
        except (OSError, TimeoutError):
            pass
        time.sleep(0.05)
    raise AssertionError("no healthy response within 60 seconds")


image = sys.argv[1]
with tempfile.TemporaryDirectory() as root:
    for number in range(5):
        name = "dispatch-cold-" + uuid.uuid4().hex[:12]
        port = free_port()
        directory = root + "/" + str(number)
        import os
        os.makedirs(directory)
        docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
               "-e", f"PORT={port}", "-p", f"127.0.0.1:{port}:{port}",
               "-v", f"{directory}:/data", image)
        try:
            elapsed = wait_ready(port)
            print(json.dumps({"cold_start": number+1, "ready_seconds": elapsed}), flush=True)
            if number == 4:
                seed = {"restaurants": [{"restaurant_id": "r1", "location": {"x": 10, "y": 10},
                                         "prep_seconds": 600}],
                        "couriers": [{"courier_id": "c1", "location": {"x": 10, "y": 10},
                                      "token": "courier-token"}],
                        "customers": [{"customer_id": "u1", "token": "customer-token"}],
                        "ops_token": "ops-token"}
                assert call(port, "POST", "/_test/reset", seed)[0] == 204
                placed = call(port, "POST", "/orders", {"restaurant_id": "r1",
                    "dropoff": {"x": 11, "y": 10}, "price": 8400, "at": 100},
                    "customer-token", "placed-once")
                assert placed[0] == 201
                docker("kill", "--signal=KILL", name)
                docker("start", name)
                resumed = wait_ready(port)
                repeated = call(port, "POST", "/orders", {"restaurant_id": "r1",
                    "dropoff": {"x": 11, "y": 10}, "price": 8400, "at": 100},
                    "customer-token", "placed-once")
                assert repeated == placed, (placed, repeated)
                assert call(port, "GET", "/summary", token="ops-token")[1]["accepted"] == 1
                print(json.dumps({"abrupt_restart": "pass", "ready_seconds": resumed}), flush=True)
                def place(index):
                    body = {"restaurant_id": "r1", "dropoff": {"x": 11 + index % 10, "y": 10},
                            "price": 8400, "at": 100}
                    return call(port, "POST", "/orders", body, "customer-token", f"parallel-{index}")

                with ThreadPoolExecutor(max_workers=50) as pool:
                    answers = list(pool.map(place, range(50)))
                assert all(status in (201, 409) for status, _ in answers)
                ids = [answer["order"]["order_id"] for status, answer in answers if status == 201]
                assert len(ids) == len(set(ids))
                assert call(port, "GET", "/summary", token="ops-token")[1]["accepted"] == 1 + len(ids)
                print(json.dumps({"concurrent_requests": 50, "accepted": len(ids),
                                  "unique_order_ids": True}), flush=True)
        finally:
            docker("rm", "-f", name)
