# Dispatch Stage 4

This folder is a complete HTTP service descended from frozen Stage 3 tree
`0b0b114dc65da91543d05f8561dc76ecddb8aada`. It keeps the cumulative
capacity, route, shared-pay, historical-read, traffic, shift, scheduling,
late-report, ETA and console contracts. Stage 4 adds cancellation, permanent
courier offline status, undo of the last stop report and two-restaurant orders.

`model.py` validates inputs and computes exact time and money. `policy.py`
plans stops and owns the single dispatch-and-route publication boundary.
`service.py` orders authorization, validation, retries and time checks; handles
state transitions, historical reads and earlier-stage imports. `storage.py`
commits SQLite WAL deltas before responses and recovers them after SIGKILL.
`server.py` handles HTTP and serves separate UTF-8 static console files.
The import migration reconstructs each courier's last report from completed
responses, allowing an immediate Stage 4 undo after a Stage 1/2/3 import.

The carried Phase 1 strategy searches stop-pair insertions with at most 5,000
evaluations and a 0.12-second hard cutoff, returning its best safe answer.
Two-restaurant orders try adjacent pickups in either order before their
dropoff under the same bound. Bounded searches after reports repair held routes
and planned pairs (32/0.02 seconds and 64/0.02 seconds); small-fleet exchange
uses 104/0.02 seconds. Offline and undo remove invalid assignments, then
reinsert released orders by promise within a 0.15-second response budget.
`policy.publish` checks capacity, exact route stops, next-stop pinning and
offline/shift eligibility before exposing assignments. See
[INVARIANTS.md](INVARIANTS.md) for mutation sites and verification cases.

The Phase 2 finalist models an unheld pickup's earliest departure as
`ready_at - 900`; the actual dispatch window remains 1,800 seconds. The
timestamped diagnosis, seed split, 240 audited tuning/holdout runs, finalist
manifest and family summary are in `experiments_phase2/`. The untouched
eight-case Coder holdout favored this planning rule by 1.460 unclamped
normalized points versus the accepted Phase 1 floor. This is an implementer
comparison; independent validation against the strongest Stage 4 baseline
determines whether the revision replaces that floor.

`run_phase1_control.py` records five audited generated days in
`phase1_control.jsonl`, comparing the carried strategy with a simple 75%
admission, sunk-held policy control. That control shares this service's route
publication and is not the independent strongest Stage 4 starting baseline;
formal score parity is determined by the separate reviewer comparison.

The `/console` page reads only same-host API endpoints with the entered ops
token. It displays exact contractual values alongside readable copies, with
automatic refresh, filtering including cancelled orders, row details and
order lookup beyond the first 50. Courier routes show `second_pickup` and the
summary shows `cancelled`.

See [RUN.md](RUN.md) for build, run and test commands.
