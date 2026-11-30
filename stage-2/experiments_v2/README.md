# Stage 2 repaired-floor experiments

The accepted floor is `b9aa8315fc2d0bffe65d3fb64feffb415ac7e0e5`.
`diagnostics.jsonl` contains 12 audited floor days on seeds 3101–3102, recorded
and posted to the room before any scheduling-policy change. The Reviewer found
that floor equal to its strongest valid Stage 2 starting policy on 12 separate
private HTTP days. The diagnostic log uses the floor as a baseline proxy for its
new seeds, and breaks the ceiling gap into refused, late and lost orders.

`runs.jsonl` contains exactly 240 additional scored in-process days after that
post. Every row has a UTC `recorded_at`, seed, size, courier condition, family,
constants, score, baseline score, ceiling, response timing and audit result.
The first 216 rows tune on seeds 3101–3104: 24 floor controls; 64 acceptance
threshold, 64 lateness-limit, 32 immediate-dispatch and 32 bounded-exchange
runs. The final 24 rows use untouched holdout seeds 3201–3202: 12 floor
controls and six matched cases for each of two preselected finalists.

The paired eight-case tuning means in unclamped points over the floor were:
70% acceptance threshold +9.118; 2100-second lateness limit +0.243; best
immediate dispatch -84.654; 32-move exchange +7.351. The matched six-case
holdout means were +2.126 for 70% threshold and +4.387 for 32-move exchange.
Exchange was selected. Its holdout deltas by size were +19.328 at 300/20,
+0.784 at scarce 800/10, +1.336 at default 3000/120, +5.357 at 1500/60,
+0.495 at scarce 3000/40, and -0.981 at maximum 5000/200. The separate
Reviewer's private validation, not this holdout, determines formal acceptance.

Run from Ubuntu WSL, with `KICKOFF` set to the official package path:

```sh
python experiments_v2/diagnose.py "$KICKOFF"
python experiments_v2/run.py "$KICKOFF"
python experiments_v2/holdout.py "$KICKOFF" experiments_v2/holdout_selection.json
python experiments_v2/summarize.py
```

These scripts append records and resume completed tuning/holdout cases. To
reproduce from an empty log, use a fresh copy of the stage folder. The simulator
comes from `$KICKOFF/challenges/dispatch/test/world.py`; HTTP and storage are
excluded from the inner tuning loop. Full-service checks qualify the winner.
