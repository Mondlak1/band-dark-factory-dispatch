# Stage 1 phase 2 experiments

`runs.jsonl` records every scored in-process run. Each row names the strategy family,
parameters, published generator seed and size, raw day value, literal §12 baseline,
all-on-time ceiling, unclamped and published-clamped score, and slowest core response.
The original 280 rows and 60 bounded-repair rows use tuning seeds 1001–1004 only.
Reviewer validation seeds remain separate.

Run from `stage-1/` in Ubuntu WSL with the kickoff at the path shown:

```sh
/root/band-harness-venv/bin/python experiments/diagnose.py /mnt/c/BAND-Factory-20261124/kickoff
/root/band-harness-venv/bin/python experiments/run.py /mnt/c/BAND-Factory-20261124/kickoff threshold
/root/band-harness-venv/bin/python experiments/run.py /mnt/c/BAND-Factory-20261124/kickoff late
/root/band-harness-venv/bin/python experiments/run.py /mnt/c/BAND-Factory-20261124/kickoff immediate
/root/band-harness-venv/bin/python experiments/run.py /mnt/c/BAND-Factory-20261124/kickoff swap
/root/band-harness-venv/bin/python experiments/finalists.py /mnt/c/BAND-Factory-20261124/kickoff
/root/band-harness-venv/bin/python experiments/repair.py /mnt/c/BAND-Factory-20261124/kickoff 128:arrival:0.1
```

These scripts append to `runs.jsonl`; use a fresh copy to repeat the sweep without
duplicating rows. The production image copies only the service modules, not these scripts.

## Tuning result

The score is `100 × (value − baseline) / (ceiling − baseline)`. Means below are
unclamped, so a loss remains visible. All strategies passed the published simulator
audit on their scored runs. The baseline and strongest final contenders ran on four
seeds at all six sizes: 300/20, 800/10, 1500/60, 3000/40, 3000/120, and 5000/200.
Other variants ran on two seeds at the first four sizes.

| Family | Best tested parameters | Tuning mean | Slowest core call | Decision |
|---|---|---:|---:|---|
| Literal §12 floor | 75% threshold, 1800 s queue horizon | 0.000 (24) | 0.029 s | Keep as fallback |
| Fixed threshold | 70%, 1800 s | −0.210 (24) | 0.035 s | Drop: loses default and maximum days |
| Queue horizon | 75%, 2400 s | −0.480 (8) | 0.023 s | Drop: lower mean |
| Dispatch now | 50%, value priority | −111.035 (8) | 0.010 s | Drop: busy couriers make it refuse too much |
| One-order exchange | 75%, 12 ms search cutoff | +10.814 (24) | 0.025 s | Keep for independent validation |

The exchange strategy's tuning mean by size was +40.525 (300/20), +2.497
(800/10 scarce), +10.629 (1500/60), +2.410 (3000/40 scarce), +6.354
(3000/120 default), and +2.470 (5000/200 maximum). One maximum scenario was
−0.437; no per-scenario floor is imposed. Reviewer validation mean is pending.

For the integrated HTTP candidate under 2 vCPU and 3 GiB, the published 3000/120
seed 13 day had value 22,016,179 and slowest response 0.044 s; the 5000/200 seed 19
day had value 35,715,788 and slowest response 0.061 s. Both passed `world.audit`.
An initial reviewer-style 5000/200 run including a full-volume SIGKILL restart
peaked at 0.352 s, above the 0.3 s qualification limit. SQLite automatic WAL
checkpointing was a plausible source of the isolated write pause, so the service
now checkpoints on reset/import, after durable full-sync commits. On the changed
image, that same maximum-volume restart check peaked at 0.140 s, recovered in
1.46 s, and passed replay and audit; a second 5000/200 day peaked at 0.082 s.
The reviewer later rejected that revision: two of three maximum-volume HTTP days
exceeded 0.3 s, and the 12 ms cutoff made scores vary between repeats. Its 12-day
private validation mean was +2.560 unclamped, but latency disqualified it.

## Bounded repair

The final 60 logged tuning runs compare 64 and 128 evaluated moves, target order
by id or estimated arrival, and then repeat the selected 128/arrival variant with
a 100 ms wall-clock safety cutoff. Each variant has 12 cases: seeds 1003–1004 at
all six sizes. Their unclamped means against the literal floor were:

| Cap and target order | Mean |
|---|---:|
| 64, arrival | +2.976 |
| 64, id | +4.683 |
| 128, arrival, 50 ms | +6.910 |
| 128, id | +6.796 |
| 128, arrival, 100 ms | +6.910 |

The 100 ms confirmation produced the same value as the 50 ms run on every one
of its 12 tuning cases. Per-case scores are in `runs.jsonl`. The production code
uses 128 evaluated moves and a 100 ms safety cutoff. The fixed count normally
terminates search; the clock returns the best safe plan if the host stalls.
