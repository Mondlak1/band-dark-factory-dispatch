"""Run the committed reviewer regression tests against a fresh constrained image.

Usage: python verify_reviewer_suite.py IMAGE KICKOFF
"""

import os
import socket
import subprocess
import sys
import time
import urllib.request
import uuid


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True).stdout.strip()


with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]

name = "dispatch-s4-suite-" + uuid.uuid4().hex[:12]
docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
       "-e", "PORT=8080", "-p", f"127.0.0.1:{port}:8080", sys.argv[1])
try:
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            pass
        assert time.monotonic() < deadline, "service did not become ready"
        time.sleep(0.05)
    environment = dict(os.environ, BASE_URL=base, KICKOFF=sys.argv[2])
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    "reviewer_tests/test_contract.py", "reviewer_tests/test_stage2.py",
                    "reviewer_tests/test_burst.py", "reviewer_tests/test_days.py",
                    "reviewer_tests/test_stage3.py", "reviewer_tests/test_stage4.py"],
                   check=True, env=environment)
finally:
    docker("rm", "-f", name)
