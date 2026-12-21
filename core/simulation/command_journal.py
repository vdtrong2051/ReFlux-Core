"""Durable SQLite command intent journal shared by core kernel and Command Center backend."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path

from shared.contracts.command_v1 import digest, encode, validate

TERMINAL = ("APPLIED", "REJECTED")


class Journal:
    """Durable SQLite journal ensuring idempotent command execution across restarts."""

    def __init__(self, db):
        self.db = Path(db)
        # Separate schema owned by command journal; no registry user_version change.
        with self.connect() as conn:
            conn.executescript(
                """CREATE TABLE IF NOT EXISTS d1_commands (
                id TEXT PRIMARY KEY, digest TEXT NOT NULL, command_json TEXT NOT NULL,
                state TEXT NOT NULL, result_json TEXT, attempts INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS d1_command_events (
                seq INTEGER PRIMARY KEY, command_id TEXT NOT NULL REFERENCES d1_commands(id),
                at_ms INTEGER NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS d1_events_command ON d1_command_events(command_id,seq);"""
            )

    @contextlib.contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=3)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def event(conn, id_, state, detail):
        conn.execute(
            "INSERT INTO d1_command_events(command_id,at_ms,state,detail) VALUES (?,?,?,?)",
            (id_, time.time_ns() // 1000000, state, detail),
        )

    def register(self, cmd):
        validate(cmd)
        id_, fingerprint = cmd["command_id"], digest(cmd)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT digest FROM d1_commands WHERE id=?", (id_,)).fetchone()
            if row:
                if row["digest"] != fingerprint:
                    raise ValueError("ID_CONFLICT")
            else:
                if conn.execute("SELECT COUNT(*) FROM d1_commands").fetchone()[0] >= 10000:
                    raise OverflowError("JOURNAL_FULL")
                conn.execute(
                    "INSERT INTO d1_commands(id,digest,command_json,state) VALUES (?,?,?,?)",
                    (id_, fingerprint, encode(cmd).decode(), "QUEUED"),
                )
                self.event(conn, id_, "QUEUED", "intent persisted")
        return self.get(id_)

    def transition(self, id_, state, detail="", row=None):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute("SELECT state FROM d1_commands WHERE id=?", (id_,)).fetchone()
            if not previous:
                raise KeyError(id_)
            if previous["state"] not in TERMINAL:
                conn.execute(
                    "UPDATE d1_commands SET state=?,result_json=?,attempts=attempts+? WHERE id=?",
                    (state, encode(row).decode() if row is not None else None, int(state == "SENT"), id_),
                )
                self.event(conn, id_, state, detail)
        return self.get(id_)

    def get(self, id_):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM d1_commands WHERE id=?", (id_,)).fetchone()
            if not row:
                return None
            events = [
                dict(r)
                for r in conn.execute(
                    "SELECT at_ms,state,detail FROM d1_command_events WHERE command_id=? ORDER BY seq DESC LIMIT 64",
                    (id_,),
                )
            ]
            return {
                "command_id": id_,
                "digest": row["digest"],
                "state": row["state"],
                "attempts": row["attempts"],
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "events": list(reversed(events)),
            }
