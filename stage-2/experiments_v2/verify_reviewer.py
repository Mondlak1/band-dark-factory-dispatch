"""Run the committed Stage 2 Reviewer suite against a constrained container.

Usage: python verify_reviewer.py IMAGE /path/to/kickoff
"""

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import uuid


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


def main(image, kickoff):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    name = "dispatch-stage2-review-" + uuid.uuid4().hex[:12]
    docker("run", "-d", "--name", name, "--cpus=2", "--memory=3g",
           "-e", "PORT=8080", "-p", f"127.0.0.1:{port}:8080", image)
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("service did not become ready")
            time.sleep(0.05)
        env = dict(os.environ, BASE_URL=f"http://127.0.0.1:{port}", KICKOFF=str(kickoff))
        suite = Path(__file__).resolve().parents[1] / "reviewer_tests"
        result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                 "test_contract.py", "test_stage2.py", "test_days.py"],
                                cwd=suite, env=env, check=False)
        if result.returncode:
            raise SystemExit(result.returncode)
    finally:
        docker("rm", "-f", name)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
