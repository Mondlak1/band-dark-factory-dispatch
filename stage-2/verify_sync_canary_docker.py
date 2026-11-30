"""Run the commit canary on the same bind-mounted disk path as the service.

Usage: python verify_sync_canary_docker.py IMAGE
Run in Ubuntu WSL from the kickoff, with Docker available.
"""

from pathlib import Path
import subprocess
import sys
import tempfile


with tempfile.TemporaryDirectory() as directory:
    canary = Path(__file__).with_name("verify_sync_canary.py")
    subprocess.run(["docker", "run", "--rm", "--cpus=2", "--memory=3g",
                    "-e", "CANARY_BASE=/data", "-v", f"{directory}:/data",
                    "-v", f"{canary}:/canary.py:ro", sys.argv[1],
                    "python", "/canary.py"], check=True)
