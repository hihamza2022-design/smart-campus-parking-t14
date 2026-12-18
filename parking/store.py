"""SQLite commits the domain snapshot and its audit trail together."""

import hmac
import json
import secrets
import sqlite3
from contextlib import contextmanager
from hashlib import pbkdf2_hmac
from typing import Protocol


class Repository(Protocol):
    def transaction(self, write: bool): ...


ROLES = ("driver", "host", "permits", "officer", "finance", "management", "security", "admin", "sensor")


def password_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 210000).hex()


def initial():
    users = {}
    for name in (*ROLES, "driver2", "host2"):
        salt = secrets.token_hex(16)
        users[name] = {
            "role": name.rstrip("2"),
            "enabled": True,
            "salt": salt,
            "digest": password_hash("Campus26!", salt),
        }
    state = {
        name: {}
        for name in (
            "vehicles",
            "requests",
            "permits",
            "rules",
            "violations",
            "fines",
            "evidence",
            "checks",
            "readings",
            "events",
        )
    }
    state.update(
        users=users,
        zones={"North": ["student", "staff", "visitor"], "South": ["staff"]},
        spaces={k: {"zone": z} for k, z in (("N1", "North"), ("N2", "North"), ("S1", "South"))},
        audit=[],
        serial=0,
    )
    return state


class SQLiteStore:
    def __init__(self, path):
        self.path = path
        db = sqlite3.connect(path)
        try:
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS campus (id INTEGER PRIMARY KEY, body TEXT NOT NULL)"
                )
                if not db.execute("SELECT 1 FROM campus WHERE id=1").fetchone():
                    db.execute("INSERT OR IGNORE INTO campus VALUES(1,?)", (json.dumps(initial()),))
        finally:
            db.close()

    @contextmanager
    def transaction(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                state = json.loads(db.execute("SELECT body FROM campus WHERE id=1").fetchone()[0])
                yield state
                if write:
                    db.execute("UPDATE campus SET body=? WHERE id=1", (json.dumps(state),))
        finally:
            db.close()

    def authenticate(self, name, password):
        with self.transaction() as state:
            user = state["users"].get(name)
            return bool(
                user
                and user["enabled"]
                and hmac.compare_digest(user["digest"], password_hash(password, user["salt"]))
            )
