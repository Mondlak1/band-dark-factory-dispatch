# Stage 4 invariants and publication boundary

## Structural

- A held order belongs to one courier and uses one capacity slot until delivery.
- Each held order has exactly its unreported pickup stops and one dropoff in the route;
  two-restaurant orders require both pickups before dropoff, in either order.
- A courier's `order_ids` are in dispatch order. An offline courier receives no new
  dispatch and retains only orders with at least one pickup reported.
- A cancelled order has no plan stops, dispatch, route, ledger entry or value.
- The ledger has one entry per currently delivered order. Its four money parts
  (two restaurant parts, courier, platform) sum exactly to the price.

## Monotonic and reversible

- Accepted global `at` never falls, including after a late report. Successful
  cancellation, offline and undo are never late.
- A stop report may be undone only when it is that courier's last accepted report.
  Undo removes its effects, including pay and a delivery's ledger entry. It
  returns subsequent dispatches to that courier to `placed` at undo time.
- Offline is permanent for the day; unpicked held orders return to `placed`.
- Idempotency replay returns the original status and body before stale-time or
  state checks, including after restart or import.

## Frozen and consistency

- A courier already on its way keeps its next stop. Undo starts a fresh trip to
  the restored stop at the undo's `at`, so that stop must remain first.
- Every dispatch and route is validated in `policy.publish`, the single boundary
  for externally visible assignments. Cancellation, offline, undo, placement,
  ticks and stop reports all pass through it.
- `as_of` reconstructs accepted order transitions, with an undone stop report
  absent at every time and reassignments taking effect at their own `at`.
- Committed SQLite state and retry responses precede HTTP replies; recovery
  reconstructs the same assignments, ledger and history after SIGKILL.

## Mutation sites to verify

`Service.handle` performs placement, cancellation and reports; `policy.publish`
performs dispatches, overdue rescue and route replacement; `Store.save_delta`
commits order/courier/plan/ledger/history changes. Tests should repeat and
reverse pickup, second pickup and delivery; interleave cancellation, offline,
undo and retries; and exercise concurrent couriers and all scenario sizes.
