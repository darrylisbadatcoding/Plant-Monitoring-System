"""Static configuration for the lettuce dashboard.

Values that you may want to change while the app runs (Pi address, capture
interval, grid layout) live in the SQLite `settings` table and are edited on
the Settings page. The values here are only their defaults.
"""
import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("LETTUCE_DATA_DIR", BASE_DIR / "data"))
IMAGES_DIR = DATA_DIR / "images"
CROPS_DIR = DATA_DIR / "crops"
DB_PATH = DATA_DIR / "lettuce.db"
MODELS_DIR = BASE_DIR / "models"

# --- Detection (YOLO26) -----------------------------------------------------
# Stage 1 detects individual leaves in each plot crop (box or seg weights).
# "auto" uses local weights if the file exists and is non-empty, otherwise no
# detector (each plot is classified whole). Roboflow uploads every photo, so it
# is only used when LETTUCE_DETECTOR=roboflow is set explicitly.
DETECTOR_BACKEND = os.environ.get("LETTUCE_DETECTOR", "auto")  # auto | local | roboflow | none
YOLO_WEIGHTS = MODELS_DIR / "best.pt"

ROBOFLOW_API_URL = "https://serverless.roboflow.com"
ROBOFLOW_WORKSPACE = "darryl-chan-s-workspace"
ROBOFLOW_WORKFLOW = "lettuce-detection-wytqj"

# --- Classification (EfficientNetB3, TensorFlow/Keras) ----------------------
CLASSIFIER_PATH = MODELS_DIR / "efficientnetb3_lettuce.keras"
LABELS_PATH = MODELS_DIR / "labels.json"   # JSON list, in the model's output order
CLASSIFIER_INPUT_SIZE = 300                # EfficientNetB3 default
DEFAULT_LABELS = [
    "healthy",
    "powdery_mildew",
    "downy_mildew",
    "leaf_spot_blight",
    "tip_burn",
    "nutrient_deficiency",
]


def _load_labels():
    try:
        with open(LABELS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return DEFAULT_LABELS


CLASS_LABELS = _load_labels()  # labels.json if present, else the defaults above
HEALTHY_LABEL = "healthy"
NO_PLANT_LABEL = "no_plant"


# Padding (fraction of box size) added around a detection before cropping.
CROP_PADDING = 0.08

# --- Defaults for the editable settings -------------------------------------
DEFAULT_SETTINGS = {
    "pi_url": os.environ.get("LETTUCE_PI_URL", "http://192.168.50.2:8000"),
    "capture_times": "08:00,17:00",  # local times for the twice-daily capture
    "default_mask_conf": "0.40",     # stage-1 threshold for scheduled runs and the slider default
    # 2x2 grid, normalised to the image (0..1). The outer box trims the
    # frame edges; split_x / split_y are the divider lines inside it.
    "grid_left": "0.0",
    "grid_top": "0.0",
    "grid_right": "1.0",
    "grid_bottom": "1.0",
    "grid_split_x": "0.5",
    "grid_split_y": "0.5",
}

# --- Pipeline and schedule rules ---------------------------------------------
DETECTION_FLOOR = 0.05      # detector is always run this low; the user threshold filters afterwards
DISEASE_CONF = 0.60         # a non-healthy leaf counts as diseased at or above this confidence
MASK_CONF_MIN, MASK_CONF_MAX = 0.05, 0.95   # allowed range for the stage-1 threshold
CAPTURE_GRACE_MIN = 120     # a missed scheduled capture is still taken this long afterwards
CAPTURE_RETRY_MIN = 10      # wait between retries when the Pi is unreachable
WEEKLY_RUN_DAYS = 7         # full disease analysis cadence

SLOTS = (1, 2, 3, 4)  # 1 = top-left, 2 = top-right, 3 = bottom-left, 4 = bottom-right
