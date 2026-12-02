"""SQLite persistence: cases, runs, run events (the audit log) and the vendor master."""
import json
import os
import sqlite3
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE, "data", "app.db"))
_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY, vendor_name TEXT, status TEXT, sub_status TEXT, headline TEXT,
  created_at REAL, updated_at REAL, run_count INTEGER DEFAULT 0, scenario TEXT);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, case_id TEXT, run_no INTEGER, state TEXT, started_at REAL, finished_at REAL,
  submission TEXT, files TEXT, result TEXT, engine TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts REAL, stage TEXT, kind TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS vendors (
  vendor_id TEXT PRIMARY KEY, legal_name TEXT, gstin TEXT, pan TEXT, account_number TEXT, ifsc TEXT,
  approved_on TEXT, case_id TEXT);
CREATE TABLE IF NOT EXISTS sent_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, run_id TEXT, ts REAL, recipient TEXT, subject TEXT);
"""


def conn():
    global _conn
    if _conn is None:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(SCHEMA)
        seed_vendors()
    return _conn


def q(sql, args=(), one=False):
    with _lock:
        cur = conn().execute(sql, args)
        rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def x(sql, args=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


def seed_vendors(force=False):
    c = _conn
    if force:
        c.execute("DELETE FROM vendors")
    if c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == 0:
        with open(os.path.join(BASE, "data", "vendor_master.json")) as f:
            for v in json.load(f):
                c.execute("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,NULL)",
                          (v["vendor_id"], v["legal_name"], v["gstin"], v["pan"], v["account_number"], v["ifsc"], v["approved_on"]))
    c.commit()


def reset_all():
    with _lock:
        c = conn()
        for t in ("cases", "runs", "events", "sent_messages"):
            c.execute(f"DELETE FROM {t}")
        seed_vendors(force=True)


def add_event(run_id, stage, kind, payload):
    x("INSERT INTO events (run_id, ts, stage, kind, payload) VALUES (?,?,?,?,?)",
      (run_id, time.time(), stage, kind, json.dumps(payload)))


def events_after(run_id, after_id):
    return q("SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id", (run_id, after_id))
