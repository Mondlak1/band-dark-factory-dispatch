# Run Dispatch Stage 2

Build and start from this folder, with no manual dependency setup:

```sh
docker build -t dispatch-stage-2 .
docker run --rm -p 8000:8000 -e PORT=8000 -v dispatch-stage-2-data:/data dispatch-stage-2
```

`GET /health` returns 200 when ready. Open `http://localhost:8000/console` for the
operations console. The service needs no outbound runtime network access. Mount
`/data` to keep SQLite state and completed responses across container restarts.

Run the focused core and upgrade checks from this folder in Ubuntu WSL:

```sh
/root/band-harness-venv/bin/python verify_core.py
/root/band-harness-venv/bin/python verify_contract.py
/root/band-harness-venv/bin/python verify_history.py
/root/band-harness-venv/bin/python verify_scenarios.py /mnt/c/BAND-Factory-20261124/kickoff
python verify_docker.py dispatch-stage-2
python verify_http_docker.py /mnt/c/BAND-Factory-20261124/kickoff dispatch-stage-2 19 5000 200 5
```

Run the official isolated sample from the kickoff folder, one check at a time:

```sh
cd /mnt/c/BAND-Factory-20261124/kickoff
/root/band-harness-venv/bin/python -m harness run --track dispatch \
  --repo /mnt/c/BAND-Factory-20261124/result-v8 --stage 2 --mode isolated
```

The official sample is a partial contract check. Review also includes generated
days, cold starts, SIGKILL recovery, concurrent requests, latency and console
screens at 390, 820 and 1440 pixels wide.
`verify_console_browser.py` exercises those widths with a local Chrome DevTools
session and saves screenshots under `screenshots/`; its header gives the local
browser setup. It also checks authentication, filtering, refresh and network errors.
The optional last argument to `verify_http_docker.py` samples full-volume export
latency that many times after the audited day.
