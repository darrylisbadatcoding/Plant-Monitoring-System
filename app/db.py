"""SQLite access. Images live on disk; the database stores their paths."""
import sqlite3
from datetime import date, datetime

from flask import current_app, g

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_at    TEXT NOT NULL,              -- ISO 8601, local time
    image_path  TEXT NOT NULL,              -- relative to DATA_DIR
    width       INTEGER,
    height      INTEGER,
    source      TEXT NOT NULL DEFAULT 'pi', -- pi | upload
    status      TEXT NOT NULL DEFAULT 'new',  -- new | pending | done | error
    error       TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Which grid cells hold a plant. planted_on starts a new plant in that plot.
CREATE TABLE IF NOT EXISTS plots (
    slot        INTEGER PRIMARY KEY,
    in_use      INTEGER NOT NULL,
    planted_on  TEXT NOT NULL               -- ISO date
);

-- One row per plot per pipeline run. (slot, planted_on) identifies the plant.
CREATE TABLE IF NOT EXISTS plot_results (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id          INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    slot                INTEGER NOT NULL,
    planted_on          TEXT NOT NULL,
    leaf_count          INTEGER,            -- NULL when no detector was used
    coverage            REAL,               -- union of leaf areas / cell area
    diseased_count      INTEGER,            -- NULL for growth-only runs
    plot_label          TEXT,               -- NULL for growth-only runs
    best_rejected_conf  REAL,               -- best leaf below the threshold
    UNIQUE (capture_id, slot)
);

-- One row per detected leaf. Boxes are in cell-crop pixels.
CREATE TABLE IF NOT EXISTS leaves (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    plot_result_id  INTEGER NOT NULL REFERENCES plot_results(id) ON DELETE CASCADE,
    idx             INTEGER NOT NULL,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL,
    det_conf        REAL,
    crop_path       TEXT,                   -- only written on full runs
    label           TEXT,
    confidence      REAL,
    probs_json      TEXT
);

CREATE INDEX IF NOT EXISTS idx_captures_taken ON captures(taken_at);
CREATE INDEX IF NOT EXISTS idx_results_capture ON plot_results(capture_id);
CREATE INDEX IF NOT EXISTS idx_results_slot ON plot_results(slot, planted_on);
CREATE INDEX IF NOT EXISTS idx_leaves_result ON leaves(plot_result_id);

"""


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def connect(path=None):
    """Open a connection. Used directly by the background capture thread."""
    conn = sqlite3.connect(path or config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")  # web requests + scheduler share the file
    return conn


# Columns added after the first release, added in place to existing databases.
NEW_COLUMNS = {
    "captures": {"active_slots": "TEXT", "run_kind": "TEXT", "mask_conf": "REAL", "queued_at": "TEXT",
                 "plantings": "TEXT"},   # JSON {slot: planted_on} at capture time
}


def _add_missing_columns(conn):
    for table, columns in NEW_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


# Tables from the first scaffold (one detection per plot), replaced by plot_results/leaves.
LEGACY_TABLES = ("corrections", "classifications", "detections")


def _drop_legacy(conn):
    conn.execute("DROP VIEW IF EXISTS slot_results")
    existing = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in LEGACY_TABLES:  # only drop when empty, so no data is ever lost
        if table in existing and conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0:
            conn.execute(f"DROP TABLE {table}")


def init_db(path=None):
    conn = connect(path)
    with conn:
        conn.executescript(SCHEMA)
        _add_missing_columns(conn)
        _drop_legacy(conn)
        for key, value in config.DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
        today = date.today().isoformat()
        for slot in config.SLOTS:
            conn.execute("INSERT OR IGNORE INTO plots(slot, in_use, planted_on) VALUES (?, 1, ?)", (slot, today))
    conn.close()


def get_db():
    """Per-request connection, closed by close_db at teardown."""
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def get_settings(conn):
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM settings")}


def get_plots(conn):
    return conn.execute("SELECT slot, in_use, planted_on FROM plots ORDER BY slot").fetchall()


def active_slots(conn):
    return [row[0] for row in conn.execute("SELECT slot FROM plots WHERE in_use = 1 ORDER BY slot")]


def set_plot(conn, slot, in_use, today=None):
    """Mark a plot in use or empty. Turning an empty plot on starts a new plant."""
    with conn:
        if in_use:
            conn.execute("UPDATE plots SET in_use = 1, planted_on = ? WHERE slot = ? AND in_use = 0",
                         ((today or date.today()).isoformat(), slot))
        else:
            conn.execute("UPDATE plots SET in_use = 0 WHERE slot = ?", (slot,))


def set_settings(conn, values):
    with conn:
        for key, value in values.items():
            conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
