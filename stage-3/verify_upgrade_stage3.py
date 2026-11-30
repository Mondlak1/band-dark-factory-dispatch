"""Continue an earlier-stage day after importing its export into Stage 3.

Usage: python verify_upgrade_stage3.py KICKOFF SOURCE_URL TARGET_URL STAGE [seed:orders:couriers] [steps]
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]) / "challenges" / "dispatch" / "test"))
import world  # noqa: E402

source_url, target_url, source_stage = sys.argv[2], sys.argv[3], int(sys.argv[4])
seed, count, couriers = (int(part) for part in
                         (sys.argv[5] if len(sys.argv) > 5 else "41:600:20").split(":"))
stop = int(sys.argv[6]) if len(sys.argv) > 6 else 900
source, target = world.Http(source_url), world.Http(target_url)
day = world.make_day(seed, orders=count, couriers=couriers, stage=source_stage)
played = world.World(day, source, stage=source_stage)
history = []
for _ in range(stop):
    if not played.step():
        break
    history.append((played.last, played.last_answer))
exported = source.client.get("/_test/export", timeout=10)
assert exported.status_code == 200, exported.text[:200]
imported = target.client.post("/_test/import", json=exported.json(), timeout=10)
assert imported.status_code == 204, imported.text[:200]
played.service, played.stage = target, 3
sample = history[::max(1, len(history) // 40)] + history[-1:]
for (path, token, body, key), answer in sample:
    assert target.post(path, token, body, key) == answer, (path, body)
world.audit(played)
remaining = 0
while played.step():
    remaining += 1
    if remaining % 500 == 0:
        world.audit(played)
world.audit(played)
print(json.dumps({"source_stage": source_stage, "seed": seed, "orders": count,
                  "couriers": couriers, "replayed": len(sample),
                  "remaining_steps": remaining, "value": played.result.value,
                  "audit": "pass"}), flush=True)
source.close()
target.close()
