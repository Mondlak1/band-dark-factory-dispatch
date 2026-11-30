"""Summarize timestamped Stage 2 experiment rows by family and constants."""

from collections import defaultdict
import json
from pathlib import Path


rows = [json.loads(line) for line in Path(__file__).with_name("runs.jsonl").read_text(encoding="utf-8").splitlines() if line]
groups = defaultdict(list)
for row in rows:
    key = (row["phase"], row["family"], json.dumps(row["constants"], sort_keys=True))
    groups[key].append(row)
for (phase, family, constants), sample in sorted(groups.items()):
    deltas = [row["unclamped_delta"] for row in sample]
    print(json.dumps({"phase": phase, "family": family,
                      "constants": json.loads(constants), "runs": len(sample),
                      "mean_unclamped": round(sum(deltas) / len(deltas), 6),
                      "minimum": min(deltas), "maximum": max(deltas),
                      "slowest_in_process_seconds": max(row["slowest_in_process_seconds"] for row in sample)}))
print(json.dumps({"total_runs": len(rows),
                  "all_audited": all(row["audit"] == "pass" for row in rows),
                  "all_timestamped": all("recorded_at" in row for row in rows)}))
