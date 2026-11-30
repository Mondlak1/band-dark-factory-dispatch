"""Compare the top tuning variants on additional seeds and scenario sizes."""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from diagnose import measure  # noqa: E402
from policies import swap, threshold  # noqa: E402
from run import LOG, baselines, run_one  # noqa: E402

SCENARIOS = ((300, 20), (800, 10), (1500, 60),
             (3000, 40), (3000, 120), (5000, 200))
CORE = {(300, 20), (800, 10), (1500, 60), (3000, 120)}
FINALISTS = (
    ("threshold", {"fraction": [7, 10], "late_limit": 1800}, threshold((7, 10))),
    ("swap", {"fraction": [3, 4], "shortlist": 8, "budget_seconds": 0.012},
     swap((3, 4), 8, 0.012)),
)


def record(log, row):
    line = json.dumps(row, separators=(",", ":"))
    log.write(line + "\n")
    log.flush()
    print(line, flush=True)


if __name__ == "__main__":
    floors = baselines()
    with LOG.open("a", encoding="utf-8") as log:
        for seed in (1001, 1002, 1003, 1004):
            for count, couriers in SCENARIOS:
                if seed in (1001, 1002) and (count, couriers) in CORE:
                    continue
                key = seed, count, couriers
                if key not in floors:
                    floors[key] = measure(*key)
                    record(log, floors[key])
                for family, params, chooser in FINALISTS:
                    record(log, run_one(family, params, chooser, seed, count, couriers,
                                        floors[key]))
