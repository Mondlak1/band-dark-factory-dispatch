# Stage 2 reviewer tests

These are the Reviewer's independent checks for Dispatch stage 2, written from stage-1.md and
stage-2.md. They are not part of the service image. They need `httpx` and `pytest`, which
`/root/band-harness-venv` in Ubuntu WSL has. Day-level checks import the official simulator
from the kickoff checkout. Set `KICKOFF`; the default is `../../../kickoff`.

## Contract and day tests (against a running service)

```sh
docker build -t dispatch-s2 ..
docker run -d --name s2 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18081:8080 dispatch-s2
BASE_URL=http://127.0.0.1:18081 KICKOFF=/mnt/c/BAND-Factory-20261124/kickoff \
  /root/band-harness-venv/bin/python -m pytest -q -p no:cacheprovider \
  test_contract.py test_stage2.py test_burst.py test_days.py
```

- `test_contract.py`: the stage-1 contract with the stage-2 courier record. It covers:
  - auth, and the order the service checks a request in;
  - validation, stale time, report refusals;
  - money split, value at the lateness boundaries;
  - repeated requests (including callers whose ids contain separators), 50 concurrent requests;
  - export/import.
- `test_stage2.py`:
  - capacity validation and the default of 1;
  - GET /couriers in string id order, ops only;
  - routes in every response, route and courier-record consistency, report refusal order;
  - as_of: validation, path id checked before as_of, 404 before placement, past views, the lost-order cutoff.
- `test_burst.py`: 50 concurrent orders, and 50 concurrent reports of one stop, for a single courier (capacity, routes, at-most-once).
- `test_days.py`: generated stage-2 days played by `world.World`, with `audit` during and after,
  replays mid-day, and export / wipe / import twice mid-day.

## Upgrade, Docker and console checks

```sh
KICKOFF=... python upgrade_check.py <stage-1 url> <stage-2 url> [seed:orders:couriers] [stop]
KICKOFF=... python docker_checks.py <stage-dir> cold|restart|latency|score SEED:ORDERS:COURIERS ...
```

`upgrade_check.py` plays part of a day on the stage-1 service, exports it, imports into stage 2,
replays earlier requests (they must come back exactly), then finishes the day at stage 2 with audits.

The console checks run inside the official harness image, which has Chromium:

```sh
docker create --name pw --network host -e KICKOFF=/ df-harness-runner \
  sh -c "mkdir -p /out && python /t/console_check.py http://127.0.0.1:<port> /out"
docker cp . pw:/t && docker cp <kickoff>/challenges pw:/challenges && docker start -a pw
docker cp pw:/out/. ./out/
```

- `console_check.py` covers every `data-testid` against the API and the operator checklist:
  - nothing shown before Open, the auth error and the network error;
  - the five filters, Refresh keeping the token and filter, stale responses ignored;
  - automatic refresh with a last-updated time;
  - 390/820/1440 screenshots with no overflow;
  - nothing loaded from another host, separate static files.
- `console_extra.py` covers the loading state and disabled controls, readable time/money copies,
  row details, and order lookup beyond the first 50.
