"""Stockage SQLite : emails traités, brouillons et historique de conversation."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Statuts possibles d'un email
NEW = "new"            # vu, pas encore analysé
PENDING = "pending"    # brouillon prêt, en attente de ta validation
SENT = "sent"          # réponse envoyée
IGNORED = "ignored"    # tu as dit « non »
INFO = "info"          # pas de réponse nécessaire
SKIPPED = "skipped"    # déjà présent au premier démarrage, non traité

SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_id      TEXT UNIQUE NOT NULL,
    thread_id     TEXT,
    from_addr     TEXT,
    to_addr       TEXT,
    subject       TEXT,
    message_id    TEXT,
    references_hdr TEXT,
    date_hdr      TEXT,
    body          TEXT,
    category      TEXT,
    priority      TEXT,
    summary       TEXT,
    draft         TEXT,
    status        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    role    TEXT NOT NULL,
    content TEXT NOT NULL,
    ts      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Email:
    id: int
    gmail_id: str
    thread_id: str | None
    from_addr: str
    to_addr: str
    subject: str
    message_id: str | None
    references_hdr: str | None
    date_hdr: str | None
    body: str
    category: str | None
    priority: str | None
    summary: str | None
    draft: str | None
    status: str
    created_at: str
    updated_at: str


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # --- emails -----------------------------------------------------------
    def has_email(self, gmail_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM emails WHERE gmail_id = ?", (gmail_id,)
            ).fetchone()
        return row is not None

    def count_emails(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]

    def add_email(self, status: str = NEW, **fields) -> int:
        now = _now()
        fields = {**fields, "status": status, "created_at": now, "updated_at": now}
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        with self._lock:
            cur = self._conn.execute(
                f"INSERT INTO emails ({cols}) VALUES ({marks})", tuple(fields.values())
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_email(self, email_id: int, **fields) -> None:
        fields["updated_at"] = _now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE emails SET {sets} WHERE id = ?", (*fields.values(), email_id)
            )
            self._conn.commit()

    def get_email(self, email_id: int) -> Email | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM emails WHERE id = ?", (email_id,)
            ).fetchone()
        return Email(**dict(row)) if row else None

    def list_emails(self, status: str | None = None, limit: int = 20) -> list[Email]:
        query = "SELECT * FROM emails"
        params: tuple = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        query += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(query, (*params, limit)).fetchall()
        return [Email(**dict(r)) for r in rows]

    def emails_since(self, since_iso: str) -> list[Email]:
        """Emails reçus (hors historique ignoré) depuis la date donnée, plus anciens d'abord."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM emails WHERE status != ? AND created_at > ? ORDER BY id",
                (SKIPPED, since_iso),
            ).fetchall()
        return [Email(**dict(r)) for r in rows]

    def search_emails(self, text: str, limit: int = 10) -> list[Email]:
        like = f"%{text}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM emails WHERE status != ? AND "
                "(from_addr LIKE ? OR subject LIKE ? OR body LIKE ? OR summary LIKE ?) "
                "ORDER BY id DESC LIMIT ?",
                (SKIPPED, like, like, like, like, limit),
            ).fetchall()
        return [Email(**dict(r)) for r in rows]

    # --- conversation -----------------------------------------------------
    def add_chat(self, role: str, content: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat (role, content, ts) VALUES (?, ?, ?)",
                (role, content, _now()),
            )
            self._conn.commit()

    def recent_chat(self, limit: int = 20) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM chat ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [(r["role"], r["content"]) for r in reversed(rows)]

    # --- clé / valeur -----------------------------------------------------
    def get_kv(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_kv(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()
