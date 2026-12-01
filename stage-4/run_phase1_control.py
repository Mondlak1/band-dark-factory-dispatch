"""Reproduce audited Stage 4 service and simple starting-policy control days.

This control tests the 75% admission and sunk-held interpretation using the
same publication and persistence-free harness as the candidate. It is not the
independent Reviewer's strongest baseline.
"""

import datetime
import json
from pathlib import Path
import subprocess
import sys


KICKOFF = Path(sys.argv[1]).resolve()
SCENARIOS = ((2, 24, 3), (7, 300, 20), (11, 800, 10),
             (13, 3000, 40), (17, 3000, 120))
OUTPUT = Path(__file__).with_name("phase1_control.jsonl")

with OUTPUT.open("w", encoding="utf-8") as stream:
    for seed, orders, couriers in SCENARIOS:
        for variant in ("candidate", "starting_control"):
            command = [sys.executable, str(Path(__file__).with_name("verify_generated.py")),
                       str(KICKOFF), str(seed), str(orders), str(couriers), "default"]
            if variant == "starting_control":
                command.append("starting_control")
            run = subprocess.run(command, check=True, capture_output=True, text=True)
            result = json.loads(run.stdout.strip().splitlines()[-1])
            assert result["audit"] == "pass"
            row = {"at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "variant": variant, **result}
            stream.write(json.dumps(row, sort_keys=True) + "\n")
            stream.flush()
            print(json.dumps({"seed": seed, "size": f"{orders}/{couriers}",
                              "variant": variant, "value": result["value"],
                              "audit": "pass"}), flush=True)

print(str(OUTPUT), flush=True)
