# Factory

## 1. Seat ownership and setup

| Seat (room name) | Mandate | Harness | Model, effort | Model evidence | Owns |
|---|---|---|---|---|---|
| Factory Clean Lead | `mandates/factory-clean-lead.md` | Codex | `gpt-6-sol`, high | 4 Codex session logs (one per runtime start, see section 3) record `gpt-6-sol`/high on all 148 turns, cwd `result-v8` | Opens one spec at a time, pastes the complete task and spec into the handoffs, keeps one live candidate, records verdicts, sends the final report |
| Factory Clean Coder | `mandates/factory-clean-coder.md` | Codex | `gpt-6-sol`, high | 1 Codex session log records `gpt-6-sol`/high on all 117 turns, cwd `result-v8` | Implements the open stage, runs the experiment process, commits, hands off exact SHAs |
| Factory Clean Reviewer | `mandates/factory-clean-reviewer.md` | Claude Code | `claude-opus-5-5`, provider default | 1 Claude Code session log: all 1,166 assistant turns are `claude-opus-5-5`, cwd `result-v8`. The seat also called Claude Code's advisor tool 6 times; the log attributes the advisor to `claude-fable-5-2`. `python -m harness usage` does not count advisor tokens, so they are absent from `usage.json` | Independent review of the exact SHA: private baseline, fresh private validation days, isolated harness, restarts, browser check of the operator interface, reviewer tests committed as tests-only children |

The Reviewer seat inherits the machine's global Claude Code instruction (a `graphify` skill
trigger); its mandate declares this in "Inherited Claude Code user instruction". We had
planned to give it an empty global instruction file and did not.

To stand it up:

1. Create three Band Desktop seats with these display names. Codex seats get their own empty
   `CODEX_HOME` (only `auth.json` and a `config.toml` that trusts the result repository); pin
   the Codex model with `band runtime settings --as <handle> --model gpt-6-sol --effort high`.
2. Set each seat's standing instructions to its mandate file
   (`band agent instructions set --as <handle> --instructions-file mandates/<seat>.md`).
3. Create one room with the three seats plus the human, one result repository with a Git
   identity per seat, and empty memory. Start the watchdog (section 2) on the Lead.
4. Send one dispatch message to the Lead (README reproduces ours). Nothing else is sent.

Host route: Windows 11 + WSL Ubuntu, Docker inside WSL, harness venv `/root/band-harness-venv`,
commands run from the kickoff checkout, one check at a time.

## 2. Design choices, why, and what they cost

| Choice | Why | Cost |
|---|---|---|
| Two phases per stage. Phase 1: a correct commit at parity with the Reviewer's baseline becomes the floor. Phase 2: an improvement attempt; the best accepted candidate whose validation mean beats the floor is frozen, otherwise the floor | In V7 "done = no less than the starting policy" made parity the target; the Reviewer even rejected an improvement in stage 1 | Wall-clock: 35 h 37 m vs 18 h 59 m for V7 |
| Experiment process in all three mandates: diagnose the gap by category, decision logic testable in-process, ≥200 scored runs and ≥3 structurally different strategy families per stage, separate tuning and holdout seeds, beat the strongest reading of the baseline | Give improvement a method instead of a hope | Coder 2,647 tool calls (75% of all); stage 4 alone recorded 240 in-process runs and 10 families |
| Reviewer keeps its baseline private and validates on fresh days it draws itself (≥ a third small or scarce-worker days), deciding on the mean | Stop the Coder tuning to the yardstick; avoid infinite "never below baseline on any day" loops | Reviewer ≈ $104 (section 4); 10 rejections, several on 1-3 point parity gaps |
| Strict spec order: the Lead opens spec N+1 only after the Reviewer posts a formal acceptance naming the full frozen SHA; earlier folders never change after that | V7 changed `stage-3/` after the stage-4 spec was open | None observed: 0 violations (section 3) |
| Latency precondition: slowest response ≤ 30% of the limit at max volume, through real HTTP under 2 vCPU / 3 GiB, plus 5 cold starts | V7 lost a stage-1 isolated run to a >1 s cold start | Rejected `a5e9eff` (s1) and forced the WAL-fsync repair in s2 |
| Operator-interface checklist (Reviewer) and maintainable-structure rules (Coder): separate static UI files, readable values beside the exact contract values, no horizontal overflow at 390/820/1440, loading/error/empty states, paging | V7 console: 50-row cap, no detail, raw IDs/seconds/money | Rejected `2136548` (s2) on the checklist |
| External watchdog: if the Lead posts no event for 45 min, `band restart` it (max 3); it never writes in the room | V7's Lead was absent 13 h 11 m after a runtime crash | 6 automatic restarts, 3 of them false positives that cost the Lead its context (section 3) |
| Short, generic dispatch (1,178 characters) | V7's dispatch was long and prescriptive | None |

## 3. What failed and what was done by hand (honest record)

1. **Dispatch value barely moved.** Measured after the run with the same driver for both
   versions (Docker 2 vCPU / 3 GiB, the formula in `held.py`, a stand-in baseline because the
   official key is not public; 12 days: seeds 7/11/23 × 60/6, 300/12, 1200/40, 3000/120):
   stage 1 5.9 (V7 0.0), stage 2 35.1 (V7 33.9). Stages 3 and 4 have no stand-in baseline;
   share of the day's ceiling is 52.5% (V7 54.3%) and 50.2% (V7 49.7%). The Reviewer's own
   private validation found stage 4 about +6 points above its strongest baseline. The search
   process ran, but on these days it found little value above the starting policy.
2. **Watchdog restarts (automatic, no human message).** Log: `watchdog-v8.log` (kept outside
   the repository; entries reproduced here).

   | # | Time (UTC) | Reason | Effect |
   |---|---|---|---|
   | 1 | 2026-11-30 11:48:49 | Lead idle 46 min while correctly waiting for the Reviewer | False positive. No room event at the restart; the Lead's next turn (12:01:40, after the Reviewer's stage-1 acceptance at 12:01:20) started a **new Codex session without its prior history**; it rebuilt state from the room and the task board |
   | 2 | 2026-11-30 14:54:49 | Same | Same: new session at 14:55:38, no history |
   | 3 | 2026-11-30 17:20:31 | Same | Same: new session at 18:00:43, no history |
   | — | 2026-11-30 18:01:41 | The operator changed the watchdog to count any room event as activity and relaunched it (restart counter reset) | Tooling change outside the room; no message or instruction change |
   | 4-6 | 2026-12-01 19:50:37, 20:35:46, 21:21:07 | Lead idle after its final report (19:00:16) | **After the run.** `room.json` holds no event in those windows; the watchdog read Lead lifecycle events at 19:50:38, 20:35:48 and 21:21:08 through the API, which the export does not include. No new Codex session. Cap of 3 then reached; it only logged |

   The in-room relief rule (Reviewer takes coordination after 75 min of Lead silence) never fired.
3. **Seats were started through an old room.** `band chat new` needs live workers, and the
   three were stopped. They were started with `band restart --host-session` on our earlier
   room `84a04415` (inactive since 24 Nov). That room received 7 lifecycle events and no text.
4. **Event after the final report.** The last event in `room.json` is a Reviewer
   `process_exit` (code -1073741510) at 2026-12-02 09:29:32Z, when the seats were shut down
   after the run. Delivery time read from the dispatch to the Lead's final report is
   **35 h 37 m**; to the last event it is 50 h 06 m.
5. **`main` is not the submission branch.** The Lead left `main` on `0d5cb2f`, a stage-2
   candidate whose acceptance the Reviewer retracted. The submission is branch
   `stage4-frozen` (frozen tree `25c8fd2` plus the packaging commit).
6. **Not fixed:** stage 4 won 6 and lost 6 of the Reviewer's private days against its own
   Phase 1 floor; repeated max-volume scores vary about 3% with host load (Lead's final report).

**Human interventions.** (a) The single dispatch message, 2026-11-30 07:23:08Z. (b) Starting
the workers through the old room (item 3). (c) The watchdog relaunch (item 2). No other room
message, approval, instruction change or file edit was made by a human during the run.

## 4. Measured cost and time

From `room.json` (full-session export, 8,441 events, 2026-11-30 07:19:25Z → 2026-12-02 09:29:32Z):

| Measure | Value |
|---|---|
| Dispatch | 2026-11-30 07:23:08Z (the only human text) |
| Spec opened (first tool call) | s1 07:24:11Z · s2 12:03:22Z · s3 23:01:48Z · s4 2026-12-01 12:14:04Z |
| Formal acceptance (Reviewer) | s1 12:01:20Z · s2 23:00:07Z · s3 2026-12-01 12:12:32Z · s4 18:59:29Z |
| Stage durations | s1 4 h 38 m · s2 10 h 57 m · s3 13 h 11 m · s4 6 h 45 m |
| Lead final report | 2026-12-01 19:00:16Z → **35 h 37 m** after the dispatch |
| Largest gap during the run | none over 60 min |
| Frozen revisions | s1 `0b4f570` (scored service `3a32908`) · s2 `091f979` · s3 `0b0b114` (scored `e82f067`) · s4 `25c8fd2` |
| Tool calls | Coder 2,647 (75%) · Reviewer 606 (17%) · Lead 287 (8%) |
| Text messages | Lead 160 · Coder 122 · Reviewer 60 |
| Tokens, Reviewer `claude-opus-5-5` (1 session) | input 1,598 · cache write 5,372,791 · cache read 345,075,515 · output 425,625 = 350,875,529 |
| Spend, Reviewer (harness `PRICES`) | ≈ **$104.40** (cache read $69.02, cache write $26.86, output $8.51) |
| Tokens, Lead `gpt-6-sol` (4 sessions) | uncached input 1,065,212 · cache read 67,283,840 · output 153,280 = 68,502,332 |
| Tokens, Coder `gpt-6-sol` (1 session) | uncached input 3,799,121 · cache read 698,502,272 · output 1,072,579 = 703,373,972 |
| Spend, Lead + Coder | **unpriced**: the harness `PRICES` table has no `gpt-6-sol` row |
| Not counted | Reviewer advisor calls (`claude-fable-5-2`, 6 calls) |
| Total | 6 sessions, 1,122,751,833 tokens; priced part ≈ $104.40 |

`usage.json` is the unedited output of `python -m harness usage C:\BAND-Factory-20261124\result-v8
--home <Claude Code home> --home <Lead CODEX_HOME> --home <Coder CODEX_HOME>` (Windows Python).
It counted exactly the six seat sessions above; none was excluded.

## 5. How the factory catches and recovers from bad work

- The Reviewer re-runs the isolated harness on a `git archive` of the exact SHA, plays fresh
  private days on new volumes against its private baseline, kills and restarts the service
  mid-day, replays earlier-stage imports, and drives the operator interface at 390/820/1440.
  Its tests are committed into the stage folder as a tests-only child.
- A rejection names expected/observed, the smallest reproduction and the retest criterion; the
  Coder fixes in a new commit. History is never rewritten.
- Rejections that changed the work (10, plus 1 retraction):
  s1 `fb01353` (idempotency key scope) → `6a4a5e4`; `a5e9eff` (latency) → `3a32908`.
  s2 `2136548` (parity, time limit, interface checklist) → `9c1086c`; acceptance of `0d5cb2f`
  **retracted** (per-request WAL fsync stalls) → floor repaired as `b9aa831` → Phase 2 `6188924`.
  s3 `3413789`, `bf334f8`, `8a73941`, `b7da4cb` (parity on fresh private days) → `742c878`/`e82f067`;
  Phase 2 `8667fdd` rejected (below the floor), so the floor was frozen.
  s4: Phase 1 floor `ed74819` accepted, Phase 2 `25c8fd2` accepted.
- Spec order: no stage folder changed after the next spec was opened
  (`git diff 0b4f570 25c8fd2 -- stage-1`, `091f979 … -- stage-2`, `0b0b114 … -- stage-3` are empty).

### Iteration history

Stage-4 folder, seed 7, simulator, % of the day's ceiling (aborted days count 0; not the Dispatch score):

| Orders/couriers | V4 | V5 | V7 | V8 |
|---|---|---|---|---|
| 60/6 | 53.8% | 24.0% | 56.8% | 63.0% |
| 60/20 | aborts | 93.5% | 93.9% | 93.8% |
| 60/60 | 96.6% | 98.3% | 96.6% | 98.0% |
| 150/6 | aborts | −7.3% | 40.4% | 38.1% |
| 300/6 | 27.3% | aborts (1 s) | 28.8% | 28.4% |
| Mean | 35.5 | 43.2 | 63.3 | **64.3** |

(V4/V5/V7 columns are the V7 package's measurements; V8 was measured on 2 Dec with the same
days and the monitor's driver.)

V8 against V7 on the 12-day set in section 3, item 1 (same driver, both measured on 2 Dec):

| Stage | V7 | V8 | Slowest response V7 / V8 |
|---|---|---|---|
| 1 (score) | 0.0 | 5.9 | 0.17 s / 0.23 s |
| 2 (score) | 33.9 | 35.1 | 0.25 s / 0.08 s |
| 3 (% ceiling) | 54.3% | 52.5% | 0.51 s / 0.09 s |
| 4 (% ceiling) | 49.7% | 50.2% | 0.45 s / 0.12 s |

V4 → V5 made "done" mean surviving generated days; V5 → V7 raised the models and fixed the
latency abort; V7 → V8 added the two-phase improvement process, strict spec order, the
interface checklist and a Lead watchdog. V8 removed the spec-order violation, the 13 h Lead
outage and most of the latency risk, and gave the console row details, order lookup by ID
beyond the first 50 rows, auto-refresh and separate static files (it still has no paging); it did not raise Dispatch value materially, and it took almost twice as long.
