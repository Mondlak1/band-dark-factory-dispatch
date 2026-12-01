"""Run the preselected Stage 3 Phase 1 holdout against a pinned checkpoint.

Usage: python run_holdout.py KICKOFF COMPARISON_STAGE3_DIRECTORY
The two services run directly against the official generated world on fresh
in-memory states. Each audited result is appended immediately to runs.jsonl.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SELECTION = json.loads((HERE / "holdout_selection.json").read_text(encoding="utf-8"))
KICKOFF = Path(sys.argv[1]).resolve()
COMPARISON = Path(sys.argv[2]).resolve()
CANDIDATE = HERE.parent
OUTPUT = HERE / "holdout_runs.jsonl"


def play(stage_dir, revision, scenario):
    command = [sys.executable, str(stage_dir / "verify_generated.py"), str(KICKOFF),
               str(scenario["seed"]), str(scenario["orders"]),
               str(scenario["couriers"])]
    result = subprocess.run(command, cwd=stage_dir, check=True,
                            capture_output=True, text=True)
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["audit"] == "pass"
    assert (data["seed"], data["orders"], data["couriers"]) == (
        scenario["seed"], scenario["orders"], scenario["couriers"])
    row = {"recorded_at_utc": datetime.now(timezone.utc).isoformat(),
           "revision": revision, "condition": scenario["condition"], **data}
    with OUTPUT.open("a", encoding="utf-8") as log:
        log.write(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps({"revision": revision, "seed": scenario["seed"],
                      "size": f'{scenario["orders"]}/{scenario["couriers"]}',
                      "value": data["value"], "audit": "pass"}), flush=True)
    return data


if OUTPUT.exists():
    raise SystemExit(f"Refusing to overwrite existing holdout log: {OUTPUT}")

paired = []
for scenario in SELECTION["holdout"]:
    control = play(COMPARISON, SELECTION["comparison_revision"], scenario)
    candidate = play(CANDIDATE, SELECTION["policy_revision"], scenario)
    assert control["ceiling"] == candidate["ceiling"]
    denominator = control["ceiling"] - control["value"]
    assert denominator > 0
    delta = candidate["value"] - control["value"]
    points = 100 * delta / denominator
    paired.append({"seed": scenario["seed"], "condition": scenario["condition"],
                   "comparison": control["value"], "candidate": candidate["value"],
                   "ceiling": control["ceiling"], "delta_agorot": delta,
                   "unclamped_points_vs_checkpoint": points,
                   "published_points_vs_checkpoint": max(0.0, points)})
    print(json.dumps(paired[-1], sort_keys=True), flush=True)

print(json.dumps({"mean_unclamped_vs_checkpoint": sum(
    row["unclamped_points_vs_checkpoint"] for row in paired) / len(paired),
    "mean_published_vs_checkpoint": sum(
        row["published_points_vs_checkpoint"] for row in paired) / len(paired),
    "raw_total_delta_agorot": sum(row["delta_agorot"] for row in paired),
    "paired": paired}, sort_keys=True), flush=True)
