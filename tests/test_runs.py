import pytest

from app import capture
from app.capture import store_capture
from app.db import connect, set_plot
from app.jobs import Jobs
from app.pipeline import Pipeline
from tests.fakes import FakeClassifier, FakeDetector
from tests.helpers import upload


@pytest.fixture
def pipeline(tmp_path):
    return Pipeline(tmp_path, FakeDetector(), FakeClassifier())


@pytest.fixture
def fake_pi(monkeypatch, tray_jpeg):
    calls = []

    def fetch(url, timeout=30):
        calls.append(url)
        return tray_jpeg
    monkeypatch.setattr(capture, "fetch_snapshot", fetch)
    return calls


def db(client):
    return connect(client.application.config["DB_PATH"])


def test_upload_only_stores(client, tray_jpeg):
    cid = upload(client, tray_jpeg)
    row = db(client).execute("SELECT status, run_kind FROM captures WHERE id = ?", (cid,)).fetchone()
    assert tuple(row) == ("new", None)


def test_run_selected_captures_with_threshold(client, tray_jpeg):
    ids = [upload(client, tray_jpeg) for _ in range(2)]
    resp = client.post("/pipeline/run", data={"capture_ids": [str(i) for i in ids], "mask_conf": "0.6"})
    assert resp.status_code == 302
    rows = db(client).execute("SELECT status, run_kind, mask_conf FROM captures ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("done", "manual", 0.6)] * 2
    counts = dict(db(client).execute("SELECT slot, leaf_count FROM plot_results WHERE capture_id = ?", (ids[0],)))
    assert counts == {1: 2, 2: 1, 3: 0, 4: 1}


@pytest.mark.parametrize("data", [
    {"mask_conf": "0.5"},                              # nothing selected
    {"capture_ids": ["1"], "mask_conf": "1.5"},        # out of range
    {"capture_ids": ["1"], "mask_conf": "abc"},        # not a number
    {"capture_ids": ["x"], "mask_conf": "0.5"},        # bad id
])
def test_run_rejects_bad_requests(client, tray_jpeg, data):
    upload(client, tray_jpeg)
    resp = client.post("/pipeline/run", data=data, follow_redirects=True)
    assert "flash-error" in resp.get_data(as_text=True)
    assert db(client).execute("SELECT status FROM captures").fetchone()[0] == "new"


def test_queue_run_skips_pending_and_unknown(conn, tmp_path, tray_jpeg):
    jobs = Jobs(tmp_path / "test.db", tmp_path, Pipeline(tmp_path, FakeDetector(), FakeClassifier()), inline=False)
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")
    assert jobs.queue_run(conn, [cid], 0.4, "manual") == 1
    assert jobs.queue_run(conn, [cid], 0.4, "manual") == 0
    assert jobs.queue_run(conn, [999], 0.4, "manual") == 0
    row = conn.execute("SELECT status, run_kind, mask_conf, queued_at FROM captures WHERE id = ?", (cid,)).fetchone()
    assert row["status"] == "pending" and row["run_kind"] == "manual" and row["queued_at"]


def test_capture_now_runs_growth_only(client, fake_pi, tmp_path):
    assert client.post("/capture").status_code == 302
    row = db(client).execute("SELECT id, status, run_kind FROM captures").fetchone()
    assert (row["status"], row["run_kind"]) == ("done", "auto")
    assert db(client).execute("SELECT COUNT(*) FROM plot_results WHERE capture_id = ?", (row["id"],)).fetchone()[0] == 4
    assert not list((tmp_path / "crops" / "leaves").rglob("*.jpg"))


def test_capture_now_with_no_plot_in_use_never_calls_pi(client, fake_pi):
    for slot in (1, 2, 3, 4):
        set_plot(db(client), slot, False)
    page = client.post("/capture", follow_redirects=True).get_data(as_text=True)
    assert fake_pi == []
    assert db(client).execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 0
    assert "No plot is marked in use" in page


def test_gallery_has_selection_controls(client, tray_jpeg):
    upload(client, tray_jpeg)
    page = client.get("/captures").get_data(as_text=True)
    assert 'name="capture_ids"' in page and 'name="mask_conf"' in page
    assert "Not analysed" in page
    assert "1 capture" in page


def test_api_queue(client):
    assert client.get("/api/queue").get_json() == {"pending": 0}
