import sqlite3
from datetime import date

from app.db import active_slots, get_plots, init_db, set_plot


def test_init_db_seeds_four_plots_in_use(conn):
    plots = get_plots(conn)
    assert [p["slot"] for p in plots] == [1, 2, 3, 4]
    assert all(p["in_use"] == 1 and p["planted_on"] for p in plots)


def test_turning_plot_on_records_planted_on_only_when_it_was_off(conn):
    set_plot(conn, 2, False)
    assert active_slots(conn) == [1, 3, 4]
    set_plot(conn, 2, True, today=date(2026, 12, 1))
    set_plot(conn, 2, True, today=date(2026, 12, 9))   # already on: unchanged
    assert {p["slot"]: p["planted_on"] for p in get_plots(conn)}[2] == "2026-12-01"
    assert active_slots(conn) == [1, 2, 3, 4]


def test_init_db_migrates_old_captures_table(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE captures (id INTEGER PRIMARY KEY AUTOINCREMENT, taken_at TEXT NOT NULL, "
        "image_path TEXT NOT NULL, width INTEGER, height INTEGER, source TEXT NOT NULL DEFAULT 'pi', "
        "status TEXT NOT NULL DEFAULT 'pending', error TEXT)")
    old.commit()
    old.close()

    init_db(path)

    db = sqlite3.connect(path)
    cols = {r[1] for r in db.execute("PRAGMA table_info(captures)")}
    assert {"active_slots", "run_kind", "mask_conf", "queued_at"} <= cols
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"plots", "plot_results", "leaves"} <= tables
