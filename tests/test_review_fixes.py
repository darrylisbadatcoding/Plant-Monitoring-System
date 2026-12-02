"""Regression tests for the final review findings."""
import json
from datetime import date

import pytest

from app import inference
from app.capture import store_capture
from app.db import connect, set_plot
from app.growth import growth_series
from app.jobs import Jobs
from app.pipeline import Pipeline
from tests.fakes import FakeClassifier, FakeDetector
from tests.helpers import analyse, upload


@pytest.fixture
def pipeline(tmp_path):
    return Pipeline(tmp_path, FakeDetector(), FakeClassifier())


def status(conn, cid):
    return conn.execute("SELECT status FROM captures WHERE id = ?", (cid,)).fetchone()[0]


# 1. A capture left pending by a restart is picked up again.
def test_requeue_pending_after_restart(conn, tmp_path, tray_jpeg):
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")
    Jobs(tmp_path / "test.db", tmp_path, Pipeline(tmp_path, FakeDetector(), FakeClassifier())).queue_run(conn, [cid], 0.4, "manual")
    assert status(conn, cid) == "pending"            # the old process died before the worker ran it

    restarted = Jobs(tmp_path / "test.db", tmp_path, Pipeline(tmp_path, FakeDetector(), FakeClassifier()), inline=True)
    assert restarted.requeue_pending() == 1
    assert status(conn, cid) == "done"


def test_worker_survives_a_pipeline_crash(conn, tmp_path, tray_jpeg):
    class Exploding:
        def process(self, conn, capture_id):
            raise RuntimeError("database is locked")
    jobs = Jobs(tmp_path / "test.db", tmp_path, Exploding())
    jobs.run_one(conn, store_capture(conn, tmp_path, tray_jpeg, "pi"))   # must not raise


# 2. A plot result belongs to the plant that was in the plot when the photo was taken.
def test_rerun_after_replanting_keeps_the_old_plant(conn, tmp_path, tray_jpeg):
    with conn:
        conn.execute("UPDATE plots SET planted_on = '2026-11-01' WHERE slot = 2")
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")
    set_plot(conn, 2, False)
    set_plot(conn, 2, True, today=date(2026, 11, 15))   # replanted before the re-run
    Pipeline(tmp_path, FakeDetector(), FakeClassifier()).process(conn, cid)
    planted = conn.execute("SELECT planted_on FROM plot_results WHERE capture_id = ? AND slot = 2", (cid,)).fetchone()[0]
    assert planted == "2026-11-01"
    assert json.loads(conn.execute("SELECT plantings FROM captures WHERE id = ?", (cid,)).fetchone()[0])["2"] == "2026-11-01"


def test_growth_series_ignores_photos_before_planting(conn):
    with conn:
        conn.execute("UPDATE plots SET planted_on = '2026-11-15' WHERE slot = 1")
        cid = conn.execute("INSERT INTO captures(taken_at, image_path, source, status, active_slots) "
                           "VALUES ('2026-11-10T08:00:00', 'images/2026-11-10/x.jpg', 'pi', 'done', '1')").lastrowid
        conn.execute("INSERT INTO plot_results(capture_id, slot, planted_on, leaf_count, coverage) "
                     "VALUES (?, 1, '2026-11-15', 3, 0.2)", (cid,))
    assert growth_series(conn, 1) == []


# 3. A run where no leaf passed the threshold is not shown as 0% leaf cover.
def test_overview_does_not_show_zero_cover_for_a_zero_leaf_run(client, tray_jpeg):
    analyse(client, upload(client, tray_jpeg), mask_conf="0.95")    # plots 1-3 keep no leaves
    assert "Leaf cover 0%" not in client.get("/").get_data(as_text=True)


# 4. Growth-only runs never load the classifier.
def test_growth_only_run_does_not_load_the_classifier(conn, tmp_path, tray_jpeg, monkeypatch):
    def broken():
        raise ImportError("No module named 'tensorflow'")
    monkeypatch.setattr(inference, "load_classifier", broken)
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")
    with conn:
        conn.execute("UPDATE captures SET run_kind = 'auto' WHERE id = ?", (cid,))
    Pipeline(tmp_path, FakeDetector()).process(conn, cid)
    assert status(conn, cid) == "done"


# 5. The media route serves images only, never the database.
def test_media_serves_images_but_not_the_database(client, tray_jpeg):
    cid = upload(client, tray_jpeg)
    image = connect(client.application.config["DB_PATH"]).execute(
        "SELECT image_path FROM captures WHERE id = ?", (cid,)).fetchone()[0]
    assert client.get(f"/media/{image}").status_code == 200
    assert client.get("/media/test.db").status_code == 404
