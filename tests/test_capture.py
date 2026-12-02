import pytest
from PIL import Image

from app.capture import NoActivePlots, cell_crop_rel, store_capture
from app.db import connect, set_plot
from tests.helpers import upload


def test_store_capture_writes_cell_crop_per_active_plot(conn, tmp_path, tray_jpeg):
    set_plot(conn, 3, False)
    cid = store_capture(conn, tmp_path, tray_jpeg, "pi")

    row = conn.execute("SELECT * FROM captures WHERE id = ?", (cid,)).fetchone()
    assert row["status"] == "new"
    assert row["active_slots"] == "1,2,4"
    crop = Image.open(tmp_path / cell_crop_rel(cid, row["image_path"], 2))
    assert crop.size == (400, 400)
    r, g, b = crop.getpixel((200, 200))
    assert g > 150 and r < 80 and b < 80          # plot 2 is the green quadrant
    assert not (tmp_path / cell_crop_rel(cid, row["image_path"], 3)).exists()


def test_store_capture_refuses_when_no_plot_in_use(conn, tmp_path, tray_jpeg):
    for slot in (1, 2, 3, 4):
        set_plot(conn, slot, False)
    with pytest.raises(NoActivePlots):
        store_capture(conn, tmp_path, tray_jpeg, "pi")
    assert conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 0
    assert not list(tmp_path.rglob("*.jpg"))


def test_delete_removes_full_frame_and_cell_crops(client, tmp_path, tray_jpeg):
    cid = upload(client, tray_jpeg)
    assert list((tmp_path / "crops" / "cells").rglob("*.jpg"))
    client.post(f"/captures/{cid}/delete")
    assert not list(tmp_path.rglob("*.jpg"))


def test_growth_only_run_without_detector_does_not_claim_classification(client, tray_jpeg):
    cid = upload(client, tray_jpeg)
    client.application.jobs.queue_run(connect(client.application.config["DB_PATH"]), [cid], 0.4, "auto")
    page = client.get(f"/captures/{cid}").get_data(as_text=True)
    assert "No leaf detector installed" in page and "whole plot classified" not in page
