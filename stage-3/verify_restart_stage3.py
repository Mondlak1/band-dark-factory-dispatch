"""Audit a Stage 3 day across three SIGKILL restarts.

Usage: python verify_restart_stage3.py KICKOFF IMAGE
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
    return subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True).stdout.strip()


with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
name = "dispatch-stage3-restart-" + uuid.uuid4().hex[:10]
with tempfile.TemporaryDirectory() as directory:
    docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
           "-e", f"PORT={port}", "-p", f"127.0.0.1:{port}:{port}",
           "-v", f"{directory}:/data", sys.argv[2])
    try:
        url = f"http://127.0.0.1:{port}"

        def ready():
            began = time.monotonic()
            while time.monotonic() - began < 60:
                try:
                    with urllib.request.urlopen(url + "/health", timeout=1) as response:
                        if response.status == 200:
                            return round(time.monotonic() - began, 3)
                except OSError:
                    pass
                time.sleep(0.05)
            raise AssertionError("service did not become ready")

        ready()
        client = world.Http(url)
        day = world.make_day(31, orders=800, couriers=30, stage=3)
        played = world.World(day, client, stage=3)
        kills = []
        steps = 0
        while played.step():
            steps += 1
            if steps in (150, 700, 1500):
                docker("restart", "--signal", "KILL", name)
                resumed = ready()
                client.reconnect()
                played.replay_last()
                world.audit(played)
                kills.append({"step": steps, "ready_seconds": resumed})
        world.audit(played)
        assert len(kills) == 3, kills
        print(json.dumps({"value": played.result.value, "steps": steps,
                          "kills": kills, "audit": "pass"}), flush=True)
        client.close()
    finally:
        docker("rm", "-f", name)
