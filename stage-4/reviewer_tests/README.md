# Stage 4 reviewer tests

These are the Reviewer's independent checks for Dispatch stage 4, written from stage-1.md to
stage-4.md. They are not part of the service image. They need `httpx` and `pytest`, which
`/root/band-harness-venv` in Ubuntu WSL has. Day-level checks import the official simulator
from the kickoff checkout. Set `KICKOFF`; the default is `../../../kickoff`.

## Contract and day tests (against a running service)

```sh
docker build -t dispatch-s4 ..
docker run -d --name s4 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18081:8080 dispatch-s4
BASE_URL=http://127.0.0.1:18081 KICKOFF=/mnt/c/BAND-Factory-20261124/kickoff \
  /root/band-harness-venv/bin/python -m pytest -q -p no:cacheprovider \
  test_contract.py test_stage2.py test_stage3.py test_stage4.py test_burst.py test_days.py
```

- `test_contract.py`, `test_stage2.py` and `test_stage3.py`: the cumulative stage 1–3 contract,
  adapted to the stage-4 records (`offline`, `cancelled`, the second-restaurant fields).
- `test_stage4.py`:
  - cancellation: only while `placed`; `too_late` otherwise; 404 to another customer; 403 to
    a courier; key required; replay; never dispatched afterwards; value 0, including an order
    already counted as lost; `cancelled` in the summary; `status=cancelled`; `as_of`;
  - offline:
    - an `order_id` gives 422; a stale `at` gives `stale_time`; a second `offline` gives
      `wrong_state`;
    - no later dispatch to an offline courier;
    - unpicked orders go back to `placed` and picked ones are kept, with the report sent
      right after a stop as the spec says the app does;
  - undo:
    - no report yet gives `wrong_state`; the wrong order gives `wrong_order`; a stale `at`
      gives `stale_time`; an undo after an undo gives `wrong_state`;
    - a pickup undo restores status, route and location, and `as_of` shows the stop never made;
    - a delivery undo removes the ledger entry and puts back `delivered_count` and `order_ids`;
  - two-restaurant orders: validation of `second_restaurant_id`, `second_ready_at` and
    `promised_by`; three stops with either pickup first; `not_ready`; status stays
    `dispatched` until both pickups; cancel is `too_late` after one pickup; the two-restaurant
    ledger split.
- `test_burst.py`: one-courier concurrency. `test_days.py`: generated stage-4 days played by
  `world.World` with `audit`, mid-day replays and export / wipe / import.

## Upgrade, Docker and console checks

```sh
bash upgrade4.sh <stage-4 image>     # needs images rv-3a32908, rv-091f979, rv-0b0b114 (stages 1–3)
KICKOFF=... python docker_checks.py <stage-dir> cold|restart|latency|score SEED:ORDERS:COURIERS ...
```

The console checks run in the official harness image. Use `docker create` and `docker cp`
for this folder and `<kickoff>/challenges`, then `docker start -a`.

- `console_check.py`: every `data-testid`, including `summary-cancelled`, the six-option
  `orders-status`, `courier-{id}-shift` and `second_pickup` route text, plus the operator
  checklist and 390/820/1440 screenshots.
- `console_extra.py`: loading state, readable copies, row details, lookup.
