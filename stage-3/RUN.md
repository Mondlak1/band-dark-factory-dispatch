# Run Dispatch Stage 3

Build and start from this folder:

```sh
docker build -t dispatch-stage-3 .
docker run --rm -p 8000:8000 -e PORT=8000 -v dispatch-stage-3-data:/data dispatch-stage-3
```

`GET /health` returns 200 when ready. The console is at
`http://localhost:8000/console`. Runtime outbound networking is unnecessary.
Mount `/data` to retain state and completed responses across container restarts.

From Ubuntu WSL, run focused checks and generated Stage 3 scenarios:

```sh
/root/band-harness-venv/bin/python verify_core.py
/root/band-harness-venv/bin/python verify_stage3.py
/root/band-harness-venv/bin/python verify_generated.py /mnt/c/BAND-Factory-20261124/kickoff
python verify_http_docker.py /mnt/c/BAND-Factory-20261124/kickoff dispatch-stage-3 19 5000 200 5
python verify_restart_stage3.py /mnt/c/BAND-Factory-20261124/kickoff dispatch-stage-3
python verify_reviewer_suite.py dispatch-stage-3 /mnt/c/BAND-Factory-20261124/kickoff
```

For a paired policy comparison, pass `seed orders couriers default no_repair`
after the kickoff path to run the same generated day without the bounded
post-report plan repair.

`verify_upgrade_stage3.py` accepts the kickoff path, earlier-stage URL,
Stage 3 URL, source stage (1 or 2), scenario and mid-day stop count. It checks
exact old-response replay and audits the continued day. The copied reviewer
suite can be run against a live service with `BASE_URL` and `KICKOFF` set:

`verify_upgrade_docker.py KICKOFF SOURCE_IMAGE TARGET_IMAGE STAGE` starts fresh
constrained source and target containers and runs the 600/20 replay day for
Stage 1 or 2 without manual port setup.

```sh
/root/band-harness-venv/bin/pytest -q reviewer_tests/test_contract.py \
  reviewer_tests/test_stage2.py reviewer_tests/test_days.py reviewer_tests/test_burst.py
```

Run the official isolated sample from the kickoff folder, one check at a time:

```sh
cd /mnt/c/BAND-Factory-20261124/kickoff
/root/band-harness-venv/bin/python -m harness run --track dispatch \
  --repo /mnt/c/BAND-Factory-20261124/result-v8 --stage 3 --mode isolated
```

The sample is a partial contract check. The generated-day runner audits routes,
capacity, ledger, ETA and summary against the published world model.
