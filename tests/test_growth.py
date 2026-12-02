from datetime import date

import pytest

from app.db import set_plot
from app.growth import growth_series
from app.pipeline import Pipeline
from tests.fakes import FakeClassifier, FakeDetector
from tests.helpers import analyse, upload


@pytest.fixture
def pipeline(tmp_path):
    return Pipeline(tmp_path, FakeDetector(), FakeClassifier())


def add_result(conn, taken_at, slot, planted_on, leaf_count, coverage):
    with conn:
        cid = conn.execute(
            "INSERT INTO captures(taken_at, image_path, source, status, active_slots) VALUES (?, ?, 'pi', 'done', ?)",
            (taken_at, f"images/{taken_at[:10]}/x.jpg", str(slot))).lastrowid
        conn.execute(
            "INSERT INTO plot_results(capture_id, slot, planted_on, leaf_count, coverage) VALUES (?, ?, ?, ?, ?)",
            (cid, slot, planted_on, leaf_count, coverage))


@pytest.fixture
def planted(conn):
    with conn:
        conn.execute("UPDATE plots SET planted_on = '2026-11-01' WHERE slot = 1")
    add_result(conn, "2026-11-06T00:00:00", 1, "2026-11-01", 5, 0.25)
    add_result(conn, "2026-11-02T00:00:00", 1, "2026-11-01", 3, 0.10)
    add_result(conn, "2026-11-04T00:00:00", 1, "2026-11-01", 0, 0.0)     # no leaf passed the threshold
    add_result(conn, "2026-11-05T00:00:00", 1, "2026-11-01", None, None)  # no detector
    add_result(conn, "2026-10-15T00:00:00", 1, "2026-10-01", 4, 0.50)    # the previous plant
    add_result(conn, "2026-11-03T00:00:00", 2, "2026-11-01", 2, 0.05)    # another plot
    return conn


def test_growth_series_filters_and_orders(planted):
    series = growth_series(planted, 1)
    assert [p["coverage"] for p in series] == [0.10, 0.25]
    assert [p["days"] for p in series] == [1.0, 5.0]
    assert [p["leaf_count"] for p in series] == [3, 5]


def test_replanting_restarts_series(planted):
    set_plot(planted, 1, False)
    set_plot(planted, 1, True, today=date(2026, 11, 15))
    assert growth_series(planted, 1) == []


def test_plot_page_lists_cell_crops(client, tray_jpeg):
    cid = upload(client, tray_jpeg)
    page = client.get("/plots/2").get_data(as_text=True)
    assert f"{cid}_plot2.jpg" in page and "Not analysed" in page
    assert client.get("/plots/9").status_code == 404


def test_growth_api_after_a_run(client, tray_jpeg):
    assert client.get("/api/plots/1/growth").get_json() == []
    analyse(client, upload(client, tray_jpeg))
    points = client.get("/api/plots/1/growth").get_json()
    assert len(points) == 1 and points[0]["leaf_count"] == 2 and 0 < points[0]["coverage"] < 1
    assert client.get("/api/plots/3/growth").get_json() == []          # plot 3 had no leaf above 40%
