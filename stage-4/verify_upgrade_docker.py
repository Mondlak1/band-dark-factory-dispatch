"""Run a prior-stage import/replay day into a Stage 4 Docker image.

Usage: python verify_upgrade_docker.py KICKOFF SOURCE_IMAGE TARGET_IMAGE STAGE
"""

import socket
import subprocess
import sys
import time
import urllib.request
import uuid


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_ready(base):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.05)
    raise AssertionError("service was not ready within 60 seconds")


kickoff, source_image, target_image, stage = sys.argv[1:5]
names = []
try:
    urls = []
    for image in (source_image, target_image):
        name = "dispatch-upgrade-" + uuid.uuid4().hex[:12]
        local_port = port()
        docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
               "-e", "PORT=8080", "-p", f"127.0.0.1:{local_port}:8080", image)
        names.append(name)
        base = f"http://127.0.0.1:{local_port}"
        wait_ready(base)
        urls.append(base)
    subprocess.run([sys.executable, "verify_upgrade_stage4.py", kickoff,
                    *urls, stage, "41:600:20", "900"], check=True)
finally:
    for name in names:
        docker("rm", "-f", name)
