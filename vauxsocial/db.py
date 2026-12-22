"""Thin SQLite helpers, the same pattern as the sales tool. One connection per request or job."""
import os
import sqlite3
from datetime import date

from flask import current_app, g

from .config import DEFAULT_SETTINGS


def connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["VS"].DATABASE_PATH)
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, args=(), one=False):
    rows = get_db().execute(sql, args).fetchall()
    return (rows[0] if rows else None) if one else rows


def ex(sql, args=(), rowcount=False):
    """Run a change. Returns the new row id, or with rowcount=True how many rows changed."""
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.rowcount if rowcount else cur.lastrowid


NEW_COLUMNS = [
    ("members", "news_ok", "INTEGER NOT NULL DEFAULT 0"),
    ("members", "unsub_token", "TEXT"),
    ("members", "discount_code", "TEXT"),
    ("members", "shopify_customer_id", "TEXT"),
    ("members", "shopify_discount_id", "TEXT"),
    ("bookings", "reminded", "INTEGER NOT NULL DEFAULT 0"),
    ("members", "tv_ok", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn):
    for table, col, decl in NEW_COLUMNS:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def init_schema(conn):
    with open(os.path.join(os.path.dirname(__file__), "schema.sql")) as f:
        conn.executescript(f.read())
    _migrate(conn)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    if conn.execute("SELECT COUNT(*) FROM rewards").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO rewards(title, description, credit_cost, quantity, unit_label, staff_note, sort) VALUES (?,?,?,?,?,?,?)",
            [
                ("2 pints", "Any Vaux draught at Vaux Social", 1, 2, "PINTS",
                 "Check today's colour and the ticking clock, then ring up 2 Vaux Club pints at £0.", 10),
                ("6 pints", "Great for matchday", 3, 6, "PINTS",
                 "Check today's colour and the ticking clock, then ring up 6 Vaux Club pints at £0.", 20),
                ("8 cans", "Collect from the brewery or Vaux Social", 3, 8, "CANS",
                 "Check today's colour and the ticking clock, then hand over 8 cans.", 30),
            ])
    if conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 0:
        conn.execute("INSERT INTO offers(title, body, audience, sort) VALUES (?,?,?,?)",
                     ("Founding members", "Join before the end of January and keep £10 a month for as long as you stay a member.", "both", 10))
    conn.commit()


def setting(key):
    row = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return row["value"] if row else DEFAULT_SETTINGS.get(key, "")


def setting_int(key):
    try:
        return int(setting(key))
    except ValueError:
        return int(DEFAULT_SETTINGS[key])


def set_setting(key, value):
    ex("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def today():
    return current_app.config.get("TODAY_OVERRIDE") or date.today()
