# Stage 1 reviewer tests

These are the Reviewer's independent tests for Dispatch stage 1, written from the spec.
They are not part of the service image: the Dockerfile copies only the service modules.
They need `httpx` and `pytest`, which `/root/band-harness-venv` in Ubuntu WSL has. Some of
them import the official simulator from the kickoff checkout. Set `KICKOFF` to point at it;
the default is `../../../kickoff` relative to this folder.

## Contract and day tests (against a running service)

```sh
docker build -t dispatch-s1 ..
docker run -d --name s1 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18081:8080 dispatch-s1
BASE_URL=http://127.0.0.1:18081 KICKOFF=/mnt/c/BAND-Factory-20261124/kickoff \
  /root/band-harness-venv/bin/python -m pytest -q -p no:cacheprovider test_contract.py test_days.py
```

The tests reset the service themselves.

- `test_contract.py` covers spec §3–§11:
  - auth, and the order the service checks a request in;
  - validation, including bounds and wrong types;
  - stale time, and that refusals do not move the time;
  - report refusal order;
  - the money split and the ledger;
  - value at the lateness boundaries, and frozen value for undelivered orders;
  - repeated requests and request keys, including 50 concurrent identical requests and 50
    distinct ones;
  - export/import, including rejecting foreign or tampered documents.
- `test_days.py` plays generated days through the official `world.World`:
  - it calls `audit` during and after each day and replays the last request mid-day;
  - it does an export / wipe / import twice mid-day, with replay and audit.

## Docker checks (run where `docker` works)

```sh
KICKOFF=... python docker_checks.py <stage-dir> cold      # five cold starts on fresh containers
KICKOFF=... python docker_checks.py <stage-dir> restart   # SIGKILL restarts mid-day, replay + audit
KICKOFF=... python docker_checks.py <stage-dir> latency   # 5,000 orders / 200 couriers, GET timings, KILL at full volume
KICKOFF=... python docker_checks.py <stage-dir> score SEED:ORDERS:COURIERS ...   # value per generated day
```

Set `IMAGE=<tag>` to reuse a built image. Every container runs with `--cpus 2 --memory 3g`.

## Phase-2 probes

```sh
KICKOFF=... python phase2_probes.py <url> burst          # 5000/200 day to the dinner peak, then 3 bursts of 50 concurrent POST /orders, 1 s client timeout
KICKOFF=... python phase2_probes.py <url> plain31        # 800/30 seed 31 without kills: compare with `docker_checks.py restart` value
KICKOFF=... python phase2_probes.py <url> xfer21 [--xfer] # same day with/without export/wipe/import mid-day: values must match
KICKOFF=... python phase2_probes.py <url> export         # GET /_test/export timings at 5000/200
KICKOFF=... python cutoff_probe.py <stage-1 dir> <secs>  # in-process day with the exchange wall cutoff forced (0 = refuse-all safe fallback)
```
Use a fresh service per probe.
