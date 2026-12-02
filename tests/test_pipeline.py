import pytest

import config
from app import inference
from app.capture import cell_crop_rel, store_capture
from app.db import get_plots, set_plot
from app.inference import NullDetector, StubClassifier
from app.pipeline import Pipeline, summarise_leaves
from tests.fakes import FakeClassifier, FakeDetector


def run(conn, data_dir, jpeg, mask_conf, run_kind, classifier=None, detector=None):
    cid = store_capture(conn, data_dir, jpeg, "pi")
    process(conn, data_dir, cid, mask_conf, run_kind, classifier, detector)
    return cid


def process(conn, data_dir, cid, mask_conf, run_kind, classifier=None, detector=None):
    with conn:
        conn.execute("UPDATE captures SET mask_conf = ?, run_kind = ? WHERE id = ?", (mask_conf, run_kind, cid))
    Pipeline(data_dir, detector or FakeDetector(), classifier or FakeClassifier()).process(conn, cid)


def results(conn, cid):
    return {r["slot"]: r for r in conn.execute("SELECT * FROM plot_results WHERE capture_id = ?", (cid,))}


def leaves(conn, cid):
    return conn.execute(
        "SELECT l.*, r.slot, r.planted_on FROM leaves l JOIN plot_results r ON r.id = l.plot_result_id "
        "WHERE r.capture_id = ? ORDER BY r.slot, l.idx", (cid,)).fetchall()


def test_summarise_leaves():
    assert summarise_leaves([]) == ("no_plant", 0)
    assert summarise_leaves([("healthy", .9)]) == ("healthy", 0)
    assert summarise_leaves([("powdery_mildew", .85), ("powdery_mildew", .42), ("healthy", .97)]) == ("powdery_mildew", 1)
    assert summarise_leaves([("tip_burn", .7), ("leaf_spot_blight", .9), ("tip_burn", .65)]) == ("tip_burn", 3)
    assert summarise_leaves([("tip_burn", .7), ("leaf_spot_blight", .9)]) == ("leaf_spot_blight", 2)
    assert summarise_leaves([("powdery_mildew", None)]) == ("healthy", 0)   # stub classifier has no confidence


def test_threshold_keeps_leaves_and_records_best_rejected(conn, tmp_path, tray_jpeg):
    r = results(conn, run(conn, tmp_path, tray_jpeg, 0.40, "manual"))
    assert r[1]["leaf_count"] == 2 and r[1]["best_rejected_conf"] is None
    assert r[2]["leaf_count"] == 1 and r[2]["best_rejected_conf"] == pytest.approx(0.30)
    assert r[3]["leaf_count"] == 0 and r[3]["plot_label"] == "no_plant"

    assert results(conn, run(conn, tmp_path, tray_jpeg, 0.25, "manual"))[3]["leaf_count"] == 1


def test_leaf_rows_map_back_to_plot_and_plant(conn, tmp_path, tray_jpeg):
    cid = run(conn, tmp_path, tray_jpeg, 0.40, "manual")
    planted = {p["slot"]: p["planted_on"] for p in get_plots(conn)}
    rows = leaves(conn, cid)
    assert [row["slot"] for row in rows] == [1, 1, 2, 4]
    for row in rows:
        assert f"_plot{row['slot']}_leaf{row['idx']}.jpg" in row["crop_path"]
        assert (tmp_path / row["crop_path"]).is_file()
        assert row["planted_on"] == planted[row["slot"]]


def test_coverage_uses_polygon_union_or_boxes(conn, tmp_path, tray_jpeg):
    r = results(conn, run(conn, tmp_path, tray_jpeg, 0.40, "manual"))
    assert r[4]["coverage"] == pytest.approx(0.25, abs=0.02)                        # polygon
    assert r[1]["coverage"] == pytest.approx((160 * 160 + 180 * 180) / 400 ** 2, abs=0.02)   # two boxes


def test_auto_run_measures_without_classifying_or_files(conn, tmp_path, tray_jpeg):
    cid = run(conn, tmp_path, tray_jpeg, 0.40, "auto")
    r = results(conn, cid)
    assert r[1]["coverage"] > 0 and r[1]["plot_label"] is None and r[1]["diseased_count"] is None
    assert all(row["label"] is None and row["crop_path"] is None for row in leaves(conn, cid))
    assert not list((tmp_path / "crops" / "leaves").rglob("*.jpg"))
    assert conn.execute("SELECT status FROM captures WHERE id = ?", (cid,)).fetchone()[0] == "done"


def test_inactive_plot_has_no_result(conn, tmp_path, tray_jpeg):
    set_plot(conn, 2, False)
    assert sorted(results(conn, run(conn, tmp_path, tray_jpeg, 0.40, "manual"))) == [1, 3, 4]


def test_rerun_replaces_rows_and_stale_crops(conn, tmp_path, tray_jpeg):
    cid = run(conn, tmp_path, tray_jpeg, 0.25, "manual")
    assert len(leaves(conn, cid)) == 6
    process(conn, tmp_path, cid, 0.80, "manual")
    assert len(leaves(conn, cid)) == 3
    assert len(list((tmp_path / "crops" / "leaves").rglob("*.jpg"))) == 3


def test_detector_called_at_floor(conn, tmp_path, tray_jpeg):
    detector = FakeDetector()
    run(conn, tmp_path, tray_jpeg, 0.40, "manual", detector=detector)
    assert detector.calls == [config.DETECTION_FLOOR] * 4


def test_missing_cell_crop_marks_error(conn, tmp_path, tray_jpeg):
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")
    image = conn.execute("SELECT image_path FROM captures WHERE id = ?", (cid,)).fetchone()[0]
    (tmp_path / cell_crop_rel(cid, image, 1)).unlink()
    process(conn, tmp_path, cid, 0.40, "manual")
    row = conn.execute("SELECT status, error FROM captures WHERE id = ?", (cid,)).fetchone()
    assert row["status"] == "error" and row["error"]


def test_plot_label_from_classifier(conn, tmp_path, tray_jpeg):
    classifier = FakeClassifier([("powdery_mildew", .85), ("powdery_mildew", .42)])
    r = results(conn, run(conn, tmp_path, tray_jpeg, 0.40, "manual", classifier=classifier))
    assert r[1]["plot_label"] == "powdery_mildew" and r[1]["diseased_count"] == 1
    assert r[2]["plot_label"] == "healthy" and r[2]["diseased_count"] == 0


def test_no_detector_classifies_whole_cell(conn, tmp_path, tray_jpeg):
    cid = run(conn, tmp_path, tray_jpeg, 0.40, "manual", detector=NullDetector(), classifier=StubClassifier())
    r = results(conn, cid)
    assert r[1]["leaf_count"] is None and r[1]["coverage"] is None and r[1]["plot_label"] == "healthy"
    rows = leaves(conn, cid)
    assert len(rows) == 4 and all(row["det_conf"] is None for row in rows)


def test_auto_never_selects_roboflow(monkeypatch, tmp_path):
    monkeypatch.setenv("ROBOFLOW_API_KEY", "not-a-real-key")
    monkeypatch.setattr(config, "DETECTOR_BACKEND", "auto")
    monkeypatch.setattr(config, "YOLO_WEIGHTS", tmp_path / "missing.pt")
    assert inference.load_detector().name == "none"
