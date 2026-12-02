"""Blackboard ledger — SQLite. Satu database, empat tabel bersama.

jobs           : satu baris per intake, status pipeline + jejak audit (JSON)
items          : baris item hasil ekstraksi, terikat ke job
ledger_entries : entri buku kas final (nominal = string Decimal 2 desimal)
flags          : anomali/flag auditor untuk antrean review manusia
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    input_text TEXT NOT NULL,
    audit_trail TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    name TEXT NOT NULL,
    qty TEXT NOT NULL,
    unit_price TEXT NOT NULL,
    subtotal TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'lainnya',
    confidence REAL NOT NULL DEFAULT 0.0
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    date TEXT NOT NULL,
    kind TEXT NOT NULL,
    category TEXT NOT NULL,
    account TEXT NOT NULL,
    description TEXT NOT NULL,
    amount TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS flags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def db_path() -> str:
    return os.environ.get("KASIRLENS_DB", "./kasirlens.db")


@contextmanager
def connect(path: str | None = None):
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: str | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)


def create_job(conn, job_id: str, source: str, input_text: str) -> None:
    conn.execute(
        "INSERT INTO jobs (id, status, source, input_text) VALUES (?, 'queued', ?, ?)",
        (job_id, source, input_text),
    )


def get_job(conn, job_id: str):
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["audit_trail"] = json.loads(data["audit_trail"] or "{}")
    return data


def set_job_status(conn, job_id: str, status: str, error: str | None = None) -> None:
    conn.execute(
        "UPDATE jobs SET status = ?, error = ?, updated_at = datetime('now') WHERE id = ?",
        (status, error, job_id),
    )


def append_audit(conn, job_id: str, agent: str, note: dict) -> None:
    job = get_job(conn, job_id)
    trail = job["audit_trail"] if job else {}
    trail[agent] = note
    conn.execute(
        "UPDATE jobs SET audit_trail = ?, updated_at = datetime('now') WHERE id = ?",
        (json.dumps(trail, ensure_ascii=False), job_id),
    )


def list_ledger(conn, date: str | None = None):
    if date:
        rows = conn.execute(
            "SELECT * FROM ledger_entries WHERE date = ? ORDER BY id", (date,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM ledger_entries ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def insert_items(conn, job_id: str, items) -> None:
    """Simpan baris item hasil ekstraksi+klasifikasi (nominal string Decimal)."""
    from .money import line_total

    for item in items:
        conn.execute(
            "INSERT INTO items (job_id, name, qty, unit_price, subtotal,"
            " category, confidence) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job_id, item.name, str(item.qty), str(item.unit_price),
             str(line_total(item.qty, item.unit_price)),
             item.category.value, float(item.confidence)),
        )


def list_items(conn, job_id: str):
    rows = conn.execute(
        "SELECT * FROM items WHERE job_id = ? ORDER BY id", (job_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def list_open_flags(conn):
    rows = conn.execute(
        "SELECT * FROM flags WHERE status = 'open' ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]
