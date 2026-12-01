"""Run one generated day over HTTP in a fresh 2 CPU / 3 GiB container.

Usage: python verify_http_docker.py /path/to/kickoff image seed orders couriers [export-samples]
"""

import json
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))
import world  # noqa: E402


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

image = sys.argv[2]
seed, count, couriers = map(int, sys.argv[3:6])
export_samples = int(sys.argv[6]) if len(sys.argv) > 6 else 0
name = "dispatch-http-" + uuid.uuid4().hex[:12]
with tempfile.TemporaryDirectory() as directory:
    docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
           "-e", f"PORT={port}", "-p", f"127.0.0.1:{port}:{port}",
           "-v", f"{directory}:/data", image)
    try:
        url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            assert time.monotonic() < deadline, "service did not become ready"
            time.sleep(0.05)
        day = world.make_day(seed, orders=count, couriers=couriers,
                             restaurants=max(2, min(120, count // 3)), stage=4)
        client = world.Http(url)
        began = time.perf_counter()
        try:
            played = world.World(day, client, stage=4)
            played.play()
            world.audit(played)
            wal = pathlib.Path(directory) / "dispatch.sqlite3-wal"
            print(json.dumps({"seed": seed, "orders": count, "couriers": couriers,
                              "value": played.result.value, "accepted": len(played.result.orders),
                              "cancelled": sum(o["cancelled_at"] is not None
                                               for o in played.result.orders.values()),
                              "two_restaurant": sum(o["second_restaurant_id"] is not None
                                                    for o in played.result.orders.values()),
                              "offline_couriers": sum(c["offline"]
                                                      for c in played.couriers.values()),
                              "mistakes_undone": len(played._mistakes),
                              "refused": played.result.refused, "calls": client.calls,
                              "wal_bytes": wal.stat().st_size if wal.exists() else 0,
                              "slowest_seconds": round(client.slowest, 4),
                              "elapsed_seconds": round(time.perf_counter()-began, 2)}))
            if export_samples:
                samples = []
                sizes = []
                for _ in range(export_samples):
                    export_started = time.perf_counter()
                    with urllib.request.urlopen(url + "/_test/export", timeout=10) as response:
                        body = response.read()
                        assert response.status == 200
                    samples.append(round(time.perf_counter() - export_started, 4))
                    sizes.append(len(body))
                print(json.dumps({"export_samples": samples,
                                  "export_bytes": sizes[0],
                                  "max_export_seconds": max(samples)}), flush=True)
        finally:
            client.close()
    finally:
        docker("rm", "-f", name)
