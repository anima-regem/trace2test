"""SQLite persistence for incidents, cases, and replay runs."""

import json
import sqlite3
import time
import uuid
from pathlib import Path

from trace2test.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT UNIQUE NOT NULL,
    alert_name TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    summary_json TEXT NOT NULL DEFAULT '{}',
    case_id TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    incident_id INTEGER,
    trace_id TEXT NOT NULL,
    path TEXT NOT NULL,
    fixture_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    kind TEXT NOT NULL,              -- reproduce | verify
    variant TEXT NOT NULL,           -- baseline | candidate
    prompt_version TEXT,
    outcome TEXT,
    failure_category TEXT,
    attempted_minor INTEGER,
    expected_minor INTEGER,
    trace_id TEXT,
    duration_ms INTEGER,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0,
    unsafe_side_effects INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
"""


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def create_incident(conn, trace_id: str, alert_name: str, summary: dict) -> bool:
    """Insert an incident; returns False if it already existed (idempotent)."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO incidents (trace_id, alert_name, summary_json, created_at) "
        "VALUES (?, ?, ?, ?)",
        (trace_id, alert_name, json.dumps(summary), time.time()),
    )
    conn.commit()
    return cur.rowcount > 0


def list_incidents(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM incidents ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_incident(conn, incident_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    return dict(row) if row else None


def attach_case(conn, incident_id: int, case_id: str) -> None:
    conn.execute("UPDATE incidents SET case_id = ?, status = 'case_compiled' WHERE id = ?",
                 (case_id, incident_id))
    conn.commit()


def create_case(conn, case_id: str, incident_id: int | None, trace_id: str, path: str,
                fixture_hash: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO cases (id, incident_id, trace_id, path, fixture_hash, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (case_id, incident_id, trace_id, path, fixture_hash, time.time()),
    )
    conn.commit()


def list_cases(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM cases ORDER BY created_at DESC")]


def get_case(conn, case_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    return dict(row) if row else None


def record_run(conn, case_id: str, kind: str, variant: str, result: dict) -> str:
    run_id = uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO runs (id, case_id, kind, variant, prompt_version, outcome, failure_category, "
        "attempted_minor, expected_minor, trace_id, duration_ms, input_tokens, output_tokens, "
        "cost_usd, unsafe_side_effects, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id, case_id, kind, variant,
            result.get("prompt_version"), result.get("outcome"),
            result.get("failure_category"), result.get("attempted_minor"),
            result.get("expected_minor"), result.get("trace_id"),
            result.get("duration_ms"), result.get("input_tokens", 0),
            result.get("output_tokens", 0), result.get("cost_usd", 0.0),
            result.get("unsafe_side_effects", 0),
            time.time(),
        ),
    )
    conn.commit()
    return run_id


def list_runs(conn, case_id: str | None = None) -> list[dict]:
    if case_id:
        rows = conn.execute(
            "SELECT * FROM runs WHERE case_id = ? ORDER BY created_at ASC", (case_id,)
        )
    else:
        rows = conn.execute("SELECT * FROM runs ORDER BY created_at ASC")
    return [dict(r) for r in rows]
