import io

import pytest
from PIL import Image

from app import create_app
from app.db import connect, init_db
from app.inference import NullDetector, StubClassifier
from app.pipeline import Pipeline

QUADRANT_COLOURS = {1: (200, 40, 40), 2: (40, 200, 40), 3: (40, 40, 200), 4: (200, 200, 40)}


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "test.db"
    init_db(path)
    c = connect(path)
    yield c
    c.close()


@pytest.fixture
def tray_jpeg():
    """800x800 tray photo; each 2x2 quadrant is a solid colour (see QUADRANT_COLOURS)."""
    img = Image.new("RGB", (800, 800))
    for slot, colour in QUADRANT_COLOURS.items():
        x, y = (slot - 1) % 2 * 400, (slot - 1) // 2 * 400
        img.paste(colour, (x, y, x + 400, y + 400))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    return buf.getvalue()


@pytest.fixture
def pipeline(tmp_path):
    """Override in a test module to inject fake models."""
    return Pipeline(tmp_path, NullDetector(), StubClassifier())


@pytest.fixture
def client(tmp_path, pipeline):
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path, "DB_PATH": tmp_path / "test.db",
                      "INLINE_JOBS": True, "START_BACKGROUND": False, "PIPELINE": pipeline})
    return app.test_client()
