# Dispatch Stage 3

This folder is a complete HTTP service copied from frozen Stage 2. It keeps
capacities, routes, shared travel pay, historical reads, imports and the
operations console, and adds traffic, courier shifts, scheduled orders, late
reports and delivery estimates.

`model.py` validates exact integer inputs and supplies traffic-aware travel.
`policy.py` plans stops and checks capacity, shift and route invariants at one
dispatch-and-route publication boundary. `service.py` handles permissions,
request order, idempotency, state transitions, ETA, historical reads and
earlier-stage upgrades. `storage.py` commits SQLite WAL deltas before replies;
answered commits survive process or container restart, including SIGKILL.
`server.py` handles HTTP and serves the separate static console files.

The Phase 1 policy searches stop-pair insertions with a deterministic
5,000-evaluation cap and a 0.12-second safety cutoff that keeps the best safe
answer found. Admission requires a larger marginal value when courier supply
is tight or many couriers have shifts, but orders priced at least 12,500
agorot need at most 85% marginal value so a valuable partly late delivery
can still be accepted. Equal-value insertions prefer a short
plan, early delivery, or a short approach according to available courier
count. After a courier reports a stop, its remaining held stops may be
reordered by a bounded 32-evaluation, 0.02-second local search; the route is
checked again at publication. If that report leaves the courier's full plan
infeasible, a second bounded search reinserts one still-undispatched pickup
and dropoff in that courier's plan. It checks at most 64 placements and stops
after 0.02 seconds, keeping the best feasible plan found. No held stop is
removed, and the route is checked again at publication. For fleets of 16 to
24 couriers, admission may
also exchange one undispatched planned order between couriers. That search
checks at most 104 placements, stops after 0.02 seconds, and keeps the best
safe insertion if no exchange improves it. Fleets of 31 to 50 couriers use a
90% admission threshold; fleets of at least 60 use a 75% threshold after
second 40,000 to fill capacity later in the day. Travel uses the rate at
departure, and dispatches
respect shifts and the 1,800-second scheduled-order window. A report whose
event time precedes the global accepted time can still be accepted; any new
dispatch in its response uses the global time.

The console at `/console` reads only same-host API endpoints with the entered
ops token. It shows exact contractual values alongside readable copies, has
auto-refresh, status filtering, row details and order lookup beyond the first
50. Courier rows include each shift.

See [RUN.md](RUN.md) for build, run and verification commands.
