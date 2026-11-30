# Dispatch Stage 1

The HTTP adapter is `server.py`; request ordering and transitions are in `service.py`;
the queue decision is in `policy.py`; exact arithmetic and validation are in `model.py`;
durable SQLite checkpoints and deltas are in `storage.py`. See `RUN.md` for build and test commands.
The phase 2 policy also checks whether moving one waiting order to another courier's
queue improves a new insertion. It evaluates at most 128 moves and has a 100 ms
safety cutoff, returning the best safe plan found. The accepted literal §12 policy
remains as `policy.choose`. Persistence writes only changed courier queues, and
the HTTP process collects cycles at reset/import rather than during daily requests.
See `experiments/README.md` for the scored tuning record.

`verify_contract.py` checks adversarial request ordering, retries and state transfer.
`verify_scenarios.py` runs published generated days directly against the service core.
`verify_docker.py` checks five cold starts and an abrupt restart. `verify_http_docker.py`
audits a generated day through a 2 vCPU, 3 GiB Docker container. The latter three use
the official kickoff package's simulator and a fresh data directory per scenario.
