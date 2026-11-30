# Dispatch Stage 1

Build and start from this directory:

```sh
docker build -t dispatch-stage-1 .
docker run --rm -p 8000:8000 -e PORT=8000 -v dispatch-stage-1-data:/data dispatch-stage-1
```

`GET /health` is ready when it returns 200. All mutable state is committed to SQLite
before the HTTP response is sent. Mount `/data` to retain it across container removal.

Run the official sample tests from the kickoff directory in Ubuntu WSL:

```sh
wsl -d Ubuntu -u root -- bash -lc 'cd /mnt/c/BAND-Factory-20261124/kickoff && /root/band-harness-venv/bin/python -m harness run --track dispatch \
  --repo /mnt/c/BAND-Factory-20261124/result-v8 --stage 1 --mode isolated'
```
