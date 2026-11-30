# Dispatch Stage 2

This folder is a complete service built from the frozen Stage 1 implementation.
It adds courier capacities and routes, shared travel pay, historical reads, Stage 1
state import, and a self-contained operations console. Stage 1 remains unchanged.

`model.py` holds exact arithmetic and input validation. `policy.py` simulates stop
plans and publishes dispatches and routes through one checked boundary. `service.py`
handles caller permissions, request ordering, retries, state transitions, as-of
reads and upgrades. `storage.py` commits SQLite WAL deltas before a reply with
per-request sync disabled; reset and import checkpoint the WAL. This preserves
answered commits across container restart and SIGKILL while avoiding occasional
per-request fsync stalls.
`server.py` handles HTTP and serves the separate, readable files in `static/`.

The planning policy tries pickup and dropoff positions in each courier plan. It
preserves the next stop of a courier already on its way, checks on-board and held
capacity, and uses a 5,000-evaluation cap plus a 0.12-second safety cutoff that
returns the best safe plan found.
After insertion, the service may move one still-undispatched planned order to
another courier when the two plans gain more value together. This exchange checks
at most 32 target placements with a separate 0.02-second safety cutoff and keeps
the safe insertion if it finds no better valid plan. It never moves a dispatched
order or an on-the-way courier's next stop. With fewer than two couriers it
returns the insertion directly, avoiding search that cannot make an exchange.
The courier's public route is projected from the plan's held orders at the
publication boundary. Courier pay shares each completed leg among orders on board
when that leg began.

The console at `/console` reads `/summary`, `/couriers` and the first 50 `/orders`
with the entered operations token. It sends no request to another host and retains
the selected status filter on refresh. No day data appears before an authenticated
open. It refreshes automatically every 15 seconds and shows when it last read the
day. Its rows use the exact field values returned by the API, with separate
readable time and money copies; details open inside each row. An order ID lookup
outside the 50-row list reaches orders beyond that first page.

See `RUN.md` for build, run, and verification commands.
Timestamped Phase 2 diagnosis, tuning, and holdout records are in
`experiments_v2/`.
