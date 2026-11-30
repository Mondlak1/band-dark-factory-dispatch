"""Score deterministic exchange caps on existing tuning seeds and log every day."""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from run import LOG, baselines, run_one  # noqa: E402
from policy import exchange_choose  # noqa: E402


def chooser(cap, target_near, wall_cutoff_seconds):
    return lambda state, order_id, at: exchange_choose(state, order_id, at,
                                                        max_moves=cap,
                                                        target_near=target_near,
                                                        wall_cutoff_seconds=wall_cutoff_seconds)


if __name__ == "__main__":
    floors = baselines()
    scenarios = ((300, 20), (800, 10), (1500, 60),
                 (3000, 40), (3000, 120), (5000, 200))
    variants = [(int(parts[0]), parts[1] != "id" if len(parts) > 1 else True,
                 float(parts[2]) if len(parts) > 2 else 0.05)
                for parts in (arg.split(":") for arg in sys.argv[2:])]
    variants = variants or [(32, True, 0.05), (64, True, 0.05),
                            (128, True, 0.05)]
    scores = {}
    with LOG.open("a", encoding="utf-8") as log:
        for cap, target_near, wall_cutoff_seconds in variants:
            variant = f"{cap}:{'arrival' if target_near else 'id'}:{wall_cutoff_seconds}"
            scores[variant] = []
            for seed in (1003, 1004):
                for count, couriers in scenarios:
                    row = run_one("exchange_count", {"max_moves": cap,
                                                      "wall_cutoff_seconds": wall_cutoff_seconds,
                                                      "target_order": "arrival" if target_near else "id"},
                                  chooser(cap, target_near, wall_cutoff_seconds),
                                  seed, count, couriers,
                                  floors[(seed, count, couriers)])
                    log.write(json.dumps(row, separators=(",", ":")) + "\n")
                    log.flush()
                    print(json.dumps(row, separators=(",", ":")), flush=True)
                    if row["score_unclamped"] is not None:
                        scores[variant].append(row["score_unclamped"])
    print(json.dumps({variant: {"runs": len(values),
                                  "mean": sum(values) / len(values) if values else None}
                      for variant, values in scores.items()}), flush=True)
