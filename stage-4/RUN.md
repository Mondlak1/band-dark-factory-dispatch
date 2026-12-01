# Run Dispatch Stage 4

Build and start from this folder:

```sh
docker build -t dispatch-stage-4 .
docker run --rm -p 8000:8000 -e PORT=8000 -v dispatch-stage-4-data:/data dispatch-stage-4
```

`GET /health` returns 200 when ready. The console is at
`http://localhost:8000/console`. Runtime outbound networking is unnecessary.
Mount `/data` to retain state and completed responses across restarts.

From a Python environment with the official kickoff package, run focused
contract and generated-day checks:

```sh
python verify_core.py
python verify_stage3.py
python verify_stage4.py
python verify_upgrade_undo.py
python verify_generated.py /path/to/kickoff 7 300 20
python verify_generated.py /path/to/kickoff 17 3000 120
python run_phase1_control.py /path/to/kickoff
python experiments_phase2/summarize.py
```

`verify_generated.py` uses the official `world.make_day(stage=4)` model,
replays every request against a fresh in-process service, and audits the
orders, couriers, routes, ledger and summary. For real HTTP and restart checks,
use the Docker verification scripts with `dispatch-stage-4` as the image. Run
the committed reviewer suite with `BASE_URL` and `KICKOFF` set against a live
container. Earlier-stage imports should replay their completed responses
exactly before continuing the day.

Run the official isolated sample from the kickoff folder:

```sh
python -m harness run --track dispatch --repo /path/to/result-v8 --stage 4 --mode isolated
```

The sample is a partial contract check; generated days and adversarial
sequences exercise the remaining invariants.
