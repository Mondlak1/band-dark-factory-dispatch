"""Validate the Phase 2 ledger and print family and holdout results."""

from collections import defaultdict
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SELECTION = json.loads((ROOT / "selection.json").read_text(encoding="utf-8"))
ROWS = [json.loads(line) for line in (ROOT / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line]
assert len(ROWS) == 240
assert len({(r["phase"], r["variant_id"], r["seed"]) for r in ROWS}) == 240
assert all(r["audit"] == "pass" and
           r["started_at_utc"] <= r["finished_at_utc"] for r in ROWS)
assert all(r["floor_tree_sha"] == SELECTION["floor_tree_sha"] for r in ROWS)
TUNING = {r["seed"] for r in SELECTION["tuning"]}
HOLDOUT = {r["seed"] for r in SELECTION["coder_holdout"]}
assert TUNING.isdisjoint(HOLDOUT)
assert sum(r["phase"] == "tuning" for r in ROWS) == 208
assert sum(r["phase"] == "holdout" for r in ROWS) == 32
assert all(r["seed"] in (TUNING if r["phase"] == "tuning" else HOLDOUT)
           for r in ROWS)
assert sum(r["kind"] in ("small", "scarce") for r in SELECTION["coder_holdout"]) >= 3
FINALISTS = json.loads((ROOT / "finalists.json").read_text(encoding="utf-8"))
assert FINALISTS["selected_at_utc"] < min(
    r["started_at_utc"] for r in ROWS if r["phase"] == "holdout")

groups = defaultdict(list)
for row in ROWS:
    if row["variant_id"] == "floor":
        continue
    groups[(row["phase"], row["variant_id"])].append(row)
# Restore floor-control groups for the completeness checks below.
for row in ROWS:
    if row["variant_id"] == "floor":
        groups[(row["phase"], "floor")].append(row)
for phase, size in (("tuning", 4), ("holdout", 8)):
    for (row_phase, variant), rows in groups.items():
        if row_phase == phase:
            assert len(rows) == size, (phase, variant, len(rows))

families = defaultdict(list)
for (phase, variant), rows in groups.items():
    if phase != "tuning" or variant == "floor":
        continue
    mean = sum(r["unclamped_vs_floor"] for r in rows) / len(rows)
    families[rows[0]["family"]].append((mean, variant))
ranking = sorted((max(values), family) for family, values in families.items())
ranking.reverse()
print("Tuning family leaders (unclamped points versus accepted floor):")
for (mean, variant), family in ranking:
    print(f"  {family}: {variant} {mean:+.3f}")

print("Holdout finalists, seed order:")
finalist_results = []
for finalist in FINALISTS["finalists"]:
    rows = sorted(groups[("holdout", finalist["id"])], key=lambda r: r["seed"])
    mean = sum(r["unclamped_vs_floor"] for r in rows) / len(rows)
    raw = sum(r["value"] - r["floor_value"] for r in rows)
    print(f"  {finalist['family']} {finalist['id']}: "
          f"tuning {finalist['tuning_mean_unclamped_vs_floor']:+.3f}; "
          f"holdout {mean:+.3f}; raw {raw:+,}; "
          f"days {[r['unclamped_vs_floor'] for r in rows]}")
    finalist_results.append({"family": finalist["family"],
                            "variant_id": finalist["id"],
                            "tuning_mean_unclamped_vs_floor":
                            finalist["tuning_mean_unclamped_vs_floor"],
                            "holdout_mean_unclamped_vs_floor": round(mean, 6),
                            "holdout_raw_delta": raw,
                            "holdout_days": [{"seed": r["seed"],
                                              "floor_value": r["floor_value"],
                                              "candidate_value": r["value"],
                                              "unclamped_vs_floor": r["unclamped_vs_floor"]}
                                             for r in rows]})

winner = max(finalist_results, key=lambda r: (r["holdout_mean_unclamped_vs_floor"],
                                                r["variant_id"]))
summary = {"floor_tree_sha": SELECTION["floor_tree_sha"],
           "tuning_runs": 208, "holdout_runs": 32, "total_runs": 240,
           "all_audited": True, "unique_keys": 240,
           "family_tuning_leaders": [
               {"family": family, "variant_id": variant,
                "mean_unclamped_vs_floor": round(mean, 6)}
               for (mean, variant), family in ranking],
           "finalists": finalist_results,
           "selected_variant_id": winner["variant_id"],
           "selection_basis": "Highest eight-case untouched Coder holdout mean versus accepted floor"}
(ROOT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
