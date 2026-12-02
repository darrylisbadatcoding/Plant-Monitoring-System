"""Page-level checks with fake models: upload -> run pipeline -> plot crops -> leaves -> pages."""
import pytest

from app.db import connect, get_settings, set_settings
from app.pipeline import Pipeline
from tests.fakes import FakeClassifier, FakeDetector
from tests.helpers import analyse, upload


@pytest.fixture
def pipeline(tmp_path):
    return Pipeline(tmp_path, FakeDetector(), FakeClassifier())


@pytest.fixture
def offline_pi(client):
    """Point the Pi URL at a closed local port so the settings page fails fast."""
    set_settings(connect(client.application.config["DB_PATH"]), {"pi_url": "http://127.0.0.1:9"})


def test_upload_then_full_run_shows_leaf_results(client, tray_jpeg):
    cid = analyse(client, upload(client, tray_jpeg))
    page = client.get(f"/captures/{cid}").get_data(as_text=True)
    assert "0 of 2 leaves" in page                 # plot 1: two healthy leaves
    assert f"{cid}_plot1_leaf1.jpg" in page
    assert "best rejected leaf 30%" in page        # plot 2's weak leaf


def test_overview_shows_latest_disease_check_per_plot(client, tray_jpeg):
    analyse(client, upload(client, tray_jpeg))
    page = client.get("/").get_data(as_text=True)
    assert "0 of 2 leaves" in page and "No disease check yet" not in page


def test_export_lists_each_leaf_with_its_plot(client, tray_jpeg):
    cid = analyse(client, upload(client, tray_jpeg))
    csv = client.get("/export/leaves.csv").get_data(as_text=True).splitlines()
    assert csv[0].startswith("capture_id,taken_at,plot,planted_on,leaf")
    assert len(csv) == 1 + 4                        # 2 + 1 + 0 + 1 leaves at the default 0.40
    assert any(f"{cid}_plot4_leaf1.jpg" in line and ",4," in line for line in csv)


def test_pages_render(client, tray_jpeg, offline_pi):
    analyse(client, upload(client, tray_jpeg))
    for url in ["/", "/captures", "/captures?label=healthy&slot=2", "/captures/1", "/settings", "/export/leaves.csv"]:
        assert client.get(url).status_code == 200, url


def test_settings_reject_bad_grid(client, offline_pi):
    form = {"pi_url": "http://127.0.0.1:9", "grid_left": "0.6",
            "grid_top": "0", "grid_right": "0.4", "grid_bottom": "1", "grid_split_x": "0.5", "grid_split_y": "0.5",
            "capture_times": "08:00,17:00", "default_mask_conf": "0.40"}
    client.post("/settings", data=form)
    assert "Grid box must satisfy" in client.get("/settings").get_data(as_text=True)


GOOD_SETTINGS = {"pi_url": "http://127.0.0.1:9", "grid_left": "0", "grid_top": "0", "grid_right": "1",
                 "grid_bottom": "1", "grid_split_x": "0.5", "grid_split_y": "0.5",
                 "capture_times": "07:30,18:00", "default_mask_conf": "0.50"}


@pytest.mark.parametrize("field,value,message", [
    ("capture_times", "8am", "is not a time like 08:00"),
    ("default_mask_conf", "1.2", "Default confidence must be between"),
])
def test_settings_reject_bad_schedule_values(client, offline_pi, field, value, message):
    client.post("/settings", data={**GOOD_SETTINGS, field: value})
    assert message in client.get("/settings").get_data(as_text=True)


def test_settings_save_schedule_and_show_it_on_overview(client, offline_pi):
    client.post("/settings", data=GOOD_SETTINGS)
    assert "Daily at 07:30, 18:00" in client.get("/").get_data(as_text=True)
    assert get_settings(connect(client.application.config["DB_PATH"]))["default_mask_conf"] == "0.50"
