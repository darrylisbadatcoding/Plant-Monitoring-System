from datetime import datetime, time, timedelta

import pytest

from app import capture
from app.capture import CaptureError, store_capture
from app.db import get_settings, set_plot
from app.jobs import Jobs
from app.pipeline import Pipeline
from app.schedule import due_capture, parse_times, weekly_due
from tests.fakes import FakeClassifier, FakeDetector

T = [time(8), time(17)]


def at(hour, minute, day=20):
    return datetime(2026, 11, day, hour, minute)


# --- Pure functions -----------------------------------------------------------

def test_parse_times():
    assert parse_times("17:00, 08:00") == T


@pytest.mark.parametrize("bad", ["", "25:00", "8am", "08:00,08:00", "01:00,02:00,03:00,04:00,05:00"])
def test_parse_times_rejects(bad):
    with pytest.raises(ValueError):
        parse_times(bad)


@pytest.mark.parametrize("now,last,expect", [
    (at(8, 5), None, at(8, 0)),
    (at(9, 59), None, at(8, 0)),          # inside the 2-hour grace window
    (at(10, 1), None, None),              # past grace: skipped
    (at(7, 59), None, None),              # not yet
    (at(8, 10), at(8, 2), None),          # already captured
    (at(17, 30), at(8, 2), at(17, 0)),    # the afternoon slot is separate
])
def test_due_capture(now, last, expect):
    assert due_capture(now, T, last) == expect


def test_due_capture_grace_crosses_midnight():
    assert due_capture(at(0, 30, day=21), [time(23, 30)], None) == at(23, 30)


def test_weekly_due():
    now = at(12, 0)
    assert weekly_due(now, None)
    assert weekly_due(now, now - timedelta(days=7))
    assert not weekly_due(now, now - timedelta(days=6, hours=23))


# --- Jobs.tick ------------------------------------------------------------------

@pytest.fixture
def jobs(tmp_path):
    return Jobs(tmp_path / "test.db", tmp_path, Pipeline(tmp_path, FakeDetector(), FakeClassifier()), inline=True)


@pytest.fixture
def pi(monkeypatch, tray_jpeg):
    """Fake Pi: records each fetch; set pi.down = True to make it unreachable."""
    class Pi:
        calls = []
        down = False

    def fetch(url, timeout=30):
        Pi.calls.append(url)
        if Pi.down:
            raise CaptureError("Pi unreachable")
        return tray_jpeg
    monkeypatch.setattr(capture, "fetch_snapshot", fetch)
    return Pi


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0]


def test_tick_captures_once(jobs, conn, pi):
    jobs.tick(conn, at(8, 1))
    jobs.tick(conn, at(8, 2))
    assert count(conn) == 1 and len(pi.calls) == 1
    row = conn.execute("SELECT taken_at, status FROM captures").fetchone()
    assert row["taken_at"] == at(8, 1).isoformat(timespec="seconds") and row["status"] == "done"


def test_tick_throttles_retries_when_pi_is_down(jobs, conn, pi):
    pi.down = True
    for now, expected_calls in [(at(8, 1), 1), (at(8, 5), 1), (at(8, 12), 2)]:
        jobs.tick(conn, now)
        assert len(pi.calls) == expected_calls
    assert count(conn) == 0
    assert "Pi unreachable" in jobs.last_error


def test_tick_skips_when_no_plot_in_use(jobs, conn, pi):
    for slot in (1, 2, 3, 4):
        set_plot(conn, slot, False)
    jobs.tick(conn, at(8, 1))
    assert pi.calls == [] and jobs.last_error is None


def test_tick_queues_weekly_once(jobs, conn, tmp_path, tray_jpeg):
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi", taken_at=at(7, 0))
    jobs.tick(conn, at(12, 0))           # no capture due at noon; weekly run is due
    row = conn.execute("SELECT run_kind, status, queued_at FROM captures WHERE id = ?", (cid,)).fetchone()
    assert (row["run_kind"], row["status"]) == ("weekly", "done")
    assert row["queued_at"] == at(12, 0).isoformat(timespec="seconds")

    jobs.tick(conn, at(12, 1))
    assert conn.execute("SELECT queued_at FROM captures WHERE id = ?", (cid,)).fetchone()[0] == row["queued_at"]

    jobs.tick(conn, at(12, 0, day=27))   # 7 days later it is due again, but no newer photo exists:
    assert conn.execute("SELECT queued_at FROM captures WHERE id = ?", (cid,)).fetchone()[0] == row["queued_at"]
    assert get_settings(conn)["last_weekly_run"] == at(12, 0, day=27).isoformat(timespec="seconds")


def test_manual_rerun_does_not_retrigger_weekly(jobs, conn, tmp_path, tray_jpeg):
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi", taken_at=at(7, 0))
    jobs.tick(conn, at(12, 0))                                   # weekly run on cid
    jobs.queue_run(conn, [cid], 0.5, "manual", now=at(12, 5))    # user re-runs it at 50%
    jobs.tick(conn, at(12, 6))
    row = conn.execute("SELECT run_kind, mask_conf FROM captures WHERE id = ?", (cid,)).fetchone()
    assert (row["run_kind"], row["mask_conf"]) == ("manual", 0.5)


def test_weekly_keeps_a_users_full_run_on_the_latest_photo(jobs, conn, tmp_path, tray_jpeg):
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi", taken_at=at(7, 0))
    jobs.queue_run(conn, [cid], 0.6, "manual", now=at(11, 0))
    jobs.tick(conn, at(12, 0))                                   # weekly due, latest photo already analysed
    row = conn.execute("SELECT run_kind, mask_conf FROM captures WHERE id = ?", (cid,)).fetchone()
    assert (row["run_kind"], row["mask_conf"]) == ("manual", 0.6)
    later = store_capture(conn, tmp_path, tray_jpeg, "pi", taken_at=at(7, 0, day=27))
    jobs.tick(conn, at(12, 0, day=27))                           # next week: the new photo gets the weekly run
    assert conn.execute("SELECT run_kind FROM captures WHERE id = ?", (later,)).fetchone()[0] == "weekly"
