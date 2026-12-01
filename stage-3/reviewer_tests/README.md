# Stage 3 reviewer tests

These are the Reviewer's independent checks for Dispatch stage 3, written from stage-1.md,
stage-2.md and stage-3.md. They are not part of the service image. They need `httpx` and
`pytest`, which `/root/band-harness-venv` in Ubuntu WSL has. Day-level checks import the
official simulator from the kickoff checkout. Set `KICKOFF`; the default is `../../../kickoff`.

## Contract and day tests (against a running service)

```sh
docker build -t dispatch-s3 ..
docker run -d --name s3 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18081:8080 dispatch-s3
BASE_URL=http://127.0.0.1:18081 KICKOFF=/mnt/c/BAND-Factory-20261124/kickoff \
  /root/band-harness-venv/bin/python -m pytest -q -p no:cacheprovider \
  test_contract.py test_stage2.py test_stage3.py test_burst.py test_days.py
```

- `test_contract.py`: the stage-1 contract, adapted to the stage-3 record (`shift`) and to the
  stage-3 rule that a report is stale only against the courier's previous report or the
  order's `dispatched_at`.
- `test_stage2.py`:
  - capacity;
  - GET /couriers;
  - routes, report refusal order;
  - `as_of`.
- `test_stage3.py`:
  - traffic validation, and promised_by at the rate at ready_at;
  - scheduled_for validation and ready_at;
  - shift validation, dispatch only on shift, and keeping held orders after shift end;
  - late reports: stale rules, effect at their own `at`, the summary `at` not lowered, value
    recovered after the cutoff;
  - `eta`, including null for `as_of` reads and after delivery.
- `test_burst.py`: 50 concurrent orders, and 50 concurrent reports of one stop, for a single
  courier.
- `test_days.py`: generated stage-3 days played by `world.World`, with `audit` during and
  after, replays mid-day, and export / wipe / import twice mid-day.

## Upgrade, Docker and console checks

```sh
bash upgrade3.sh <stage-3 image>     # needs images rv-3a32908 (stage 1) and rv-091f979 (stage 2)
KICKOFF=... python docker_checks.py <stage-dir> cold|restart|latency|score SEED:ORDERS:COURIERS ...
```

`upgrade3.sh` plays part of a day on the frozen stage-1 and stage-2 services, imports each
export into stage 3, replays earlier requests (they must come back exactly), then finishes
the day at stage 3 with audits.

The console checks run inside the official harness image, which has Chromium. Use
`docker create` and `docker cp` for this folder and `<kickoff>/challenges`, then `docker start -a`.

- `console_check.py`: every `data-testid`, including `courier-{id}-shift`, checked against the
  API, plus the operator checklist and 390/820/1440 screenshots.
- `console_extra.py`:
  - the loading state;
  - readable time and money copies;
  - row details;
  - order lookup beyond the first 50.
