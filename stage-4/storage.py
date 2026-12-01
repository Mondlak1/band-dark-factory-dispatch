"""SQLite WAL deltas committed before reply and replayed after process restart."""

import json
import os
import pickle
import sqlite3

from model import reset_state


class Store:
    def __init__(self, directory):
        os.makedirs(directory, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(directory, "dispatch.sqlite3"),
                                  check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        # A WAL commit reaches the host kernel before its reply. NORMAL avoids
        # an fsync on every POST, so a container process killed without shutdown
        # still replays every answered commit after restart. A host power loss
        # or kernel crash is outside the container-restart contract.
        self.db.execute("PRAGMA synchronous=NORMAL")
        # Checkpoint on reset/import instead of pausing a one-second POST.
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        self.db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body BLOB NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body BLOB NOT NULL)")
        row = self.db.execute("SELECT body FROM state WHERE id=1").fetchone()
        if not row:
            self.state = reset_state({"restaurants": [], "couriers": [],
                                      "customers": [], "ops_token": "unconfigured"})
            self.save(self.state)
        else:
            self.reload()

    def reload(self):
        row = self.db.execute("SELECT body FROM state WHERE id=1").fetchone()
        state = pickle.loads(row[0]) if isinstance(row[0], bytes) else json.loads(row[0])
        for (blob,) in self.db.execute("SELECT body FROM events ORDER BY seq"):
            patch = pickle.loads(blob)
            state["at"] = patch["at"]
            state["next_id"] = patch["next_id"]
            state["orders"].update(patch["orders"])
            state["couriers"].update(patch["couriers"])
            if patch.get("queues") is not None:
                state["queues"] = patch["queues"]
            if patch.get("queue_updates") is not None:
                state["queues"].update(patch["queue_updates"])
            state["travel_pay"].update(patch.get("travel_pay", {}))
            state["departed_at"].update(patch.get("departed_at", {}))
            state["last_report_at"].update(patch.get("last_report_at", {}))
            state["last_report"].update(patch.get("last_report", {}))
            state["dispatch_history"].update(patch.get("dispatch_history", {}))
            if patch.get("ledger_replace") is not None:
                state["ledger"] = patch["ledger_replace"]
            elif patch["ledger_entry"] is not None:
                state["ledger"].append(patch["ledger_entry"])
            state["retry"].update(patch["retry"])
        self.state = state
        self.persisted_queues = {cid: tuple(queue) for cid, queue in state["queues"].items()}

    def save(self, state):
        body = sqlite3.Binary(pickle.dumps(state, protocol=5))
        with self.db:
            self.db.execute("INSERT INTO state (id,body) VALUES (1,?) "
                            "ON CONFLICT(id) DO UPDATE SET body=excluded.body", (body,))
            self.db.execute("DELETE FROM events")
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.state = state
        self.persisted_queues = {cid: tuple(queue) for cid, queue in state["queues"].items()}

    def save_delta(self, state, order_ids, courier_ids, pay_ids, history_ids,
                   queues_changed, ledger_entry, ledger_replace, retry_id):
        queue_updates = ({cid: queue for cid, queue in state["queues"].items()
                          if tuple(queue) != self.persisted_queues.get(cid)}
                         if queues_changed else None)
        patch = {"at": state["at"], "next_id": state["next_id"],
                 "orders": {ident: state["orders"][ident] for ident in order_ids},
                 "couriers": {ident: state["couriers"][ident] for ident in courier_ids},
                 "travel_pay": {ident: state["travel_pay"][ident] for ident in pay_ids},
                 "departed_at": {ident: state["departed_at"][ident]
                                 for ident in courier_ids},
                 "last_report_at": {ident: state["last_report_at"][ident]
                                    for ident in courier_ids},
                 "last_report": {ident: state["last_report"][ident]
                                 for ident in courier_ids},
                 "dispatch_history": {ident: state["dispatch_history"][ident]
                                      for ident in history_ids},
                 "queue_updates": queue_updates,
                 "ledger_entry": ledger_entry,
                 "ledger_replace": state["ledger"] if ledger_replace else None,
                 "retry": {retry_id: state["retry"][retry_id]}}
        try:
            with self.db:
                self.db.execute("INSERT INTO events (body) VALUES (?)",
                                (sqlite3.Binary(pickle.dumps(patch, protocol=5)),))
        except Exception:
            self.reload()
            raise
        self.state = state
        if queue_updates is not None:
            self.persisted_queues.update({cid: tuple(queue)
                                          for cid, queue in queue_updates.items()})
