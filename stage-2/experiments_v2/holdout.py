"""Run a preselected finalist on untouched Stage 2 holdout seeds.

Usage: python holdout.py KICKOFF SELECTION_JSON_FILE
The first 12 rows are floor controls on seeds 3201–3202 across six sizes.
The next 12 rows compare two preselected finalists on the same six cases:
small, scarce, medium, default and maximum sizes across both seeds.
"""

import json
from pathlib import Path
import sys

from run import FLOOR, LOG, SIZES, play, signature


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    finalists = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    if len(finalists) != 2:
        raise SystemExit("selection file needs exactly two finalists")
    if any(item["family"] == "accepted_floor" for item in finalists):
        raise SystemExit("select two non-floor finalists")
    rows = [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line]
    if len([row for row in rows if row.get("phase") == "tuning"]) != 216:
        raise SystemExit("216 tuning runs must finish before holdout")
    seen = {signature(row) for row in rows}
    baselines = {(row["seed"], row["orders"], row["couriers"]): row["score"]
                 for row in rows if row["family"] == "accepted_floor"}
    floor_constants = {"threshold_percent": 75, "late_limit": 1800,
                       "evaluation_cap": 5000, "wall_cutoff_seconds": 0.12}
    schedule = [("accepted_floor", floor_constants, seed, orders, couriers, condition)
                for seed in (3201, 3202)
                for orders, couriers, condition in SIZES]
    paired_days = [(3201, *SIZES[index]) for index in (0, 1, 4)]
    paired_days += [(3202, *SIZES[index]) for index in (2, 3, 5)]
    schedule += [(item["family"], item["constants"], seed, orders, couriers, condition)
                 for item in finalists
                 for seed, orders, couriers, condition in paired_days]
    for fam, settings, seed, orders, couriers, condition in schedule:
        key = (fam, json.dumps(settings, sort_keys=True), seed, orders, couriers)
        if key in seen:
            continue
        baseline = baselines.get((seed, orders, couriers))
        if fam != "accepted_floor" and baseline is None:
            raise RuntimeError("missing holdout floor control")
        row = play(fam, settings, seed, orders, couriers, condition, baseline)
        row["phase"] = "holdout"
        with LOG.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        seen.add(key)
        if fam == "accepted_floor":
            baselines[(seed, orders, couriers)] = row["score"]
        print(json.dumps({"run": len(seen), "family": fam, "seed": seed,
                          "size": f"{orders}/{couriers}", "score": row["score"],
                          "delta": row["unclamped_delta"]}), flush=True)
    final_rows = [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line]
    assert len(final_rows) == 240, len(final_rows)
    assert all(row["recorded_at"] for row in final_rows)
    for item in finalists:
        candidate = [row for row in final_rows if row["phase"] == "holdout"
                     and row["family"] == item["family"]
                     and row["constants"] == item["constants"]]
        assert len(candidate) == 6, len(candidate)
        mean = sum(row["unclamped_delta"] for row in candidate) / len(candidate)
        print(json.dumps({"holdout_family": item["family"],
                          "constants": item["constants"],
                          "holdout_mean_unclamped": round(mean, 6),
                          "floor_revision": FLOOR, "runs_total": len(final_rows)}), flush=True)


if __name__ == "__main__":
    main()
