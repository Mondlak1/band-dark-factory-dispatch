# Dispatch - Factory Clean (BAND Dark Factory, TLV 2026)

Team: Factory Clean. Track: **dispatch**. Run submitted: V8, one room
(`8fe43035-6128-4fe5-a6d7-7e337aa4b4f2`), one result repository, one human dispatch.

**Submission branch: `stage4-frozen`.** Its tree holds the Reviewer's frozen stage-4 revision
`25c8fd2` (all four folders) plus the packaging commit. `main` was left by the band on
`0d5cb2f`, a stage-2 candidate whose acceptance was retracted; do not read `main`.

## How to read this repository

| Path | What it is |
|---|---|
| `FACTORY.md` | Seats and models, design choices and their cost, what failed (including the automatic Lead restarts and every human action), measured time and spend, how bad work is caught, V4→V8 history |
| `mandates/` | One mandate per seat, Harness/Model/Effort header first |
| `room.json` | Full-session export of the room, unedited |
| `usage.json` | Tokens per model from the seats' session logs, unedited output of `python -m harness usage` |
| `stage-1/` … `stage-4/` | One complete service per stage, each with `Dockerfile`, `RUN.md`, `README.md`, its source, the Coder's verification scripts and the Reviewer's committed tests (`reviewer_tests/`) |

Models that ran: Lead and Coder `gpt-6-sol` (Codex, effort high); Reviewer `claude-opus-5-5`
(Claude Code), which also called Claude Code's advisor (`claude-fable-5-2`) 6 times.

Frozen revisions: s1 `0b4f570` (service `3a32908`), s2 `091f979`, s3 `0b0b114` (service
`e82f067`), s4 `25c8fd2`. Dispatch 2026-11-30 07:23:08Z, Lead's final report 2026-12-01
19:00:16Z (35 h 37 m).

## Running a stage

Every folder runs the same way (replace N with 1-4); each `RUN.md` has the details and the
folder's own checks:

```sh
cd stage-N
docker build -t dispatch-stage-N .
docker run --rm -p 8000:8000 -e PORT=8000 -v dispatch-stage-N-data:/data dispatch-stage-N
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/health   # 200 = ready
```

The operator console (stages 2-4) is at `http://localhost:8000/console`; its HTML, CSS and
JavaScript are separate files in `static/`. State lives in the named volume; use a new volume
name for a clean start.

Official sample checks, from the kickoff folder:

```sh
python -m harness run --track dispatch --repo /path/to/this/repo --stage N --mode isolated
```

## The dispatch we sent

The single human message (07:23:08Z, 30 Nov 2026, 1,178 characters) is the first `text`
event from the human in `room.json`. It names the kickoff, the track, the result repository,
the four spec files and the folder layout; asks the band to open a later spec only when the
stage before it is finished and never change a finished folder; to paste the complete task and
spec into every handoff; and to report exact SHAs, checks and limits. It says it is the only
human message and asks the band not to push, publish or submit.
