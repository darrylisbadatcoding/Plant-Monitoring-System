"""Model wrappers: YOLO26 leaf detector (stage 1) and EfficientNetB3 disease classifier (stage 2).

Each wrapper has a stand-in so the dashboard runs before the real models are
in place: with no detector each plot crop is treated as a single leaf, and
with no classifier every leaf is reported as healthy with no confidence.
"""
import json
import logging
import os
from dataclasses import dataclass

import numpy as np

import config

log = logging.getLogger(__name__)


# --- Detectors ---------------------------------------------------------------
# detect(image_path, conf) -> list of Detection in the image's pixels, or None
# when there is no detector. Detectors are run on one plot's cell crop.

@dataclass(frozen=True)
class Detection:
    box: tuple          # (x1, y1, x2, y2)
    conf: float
    polygon: tuple = None  # ((x, y), ...) outline when the model predicts masks


def _polygon(points):
    points = [(float(x), float(y)) for x, y in points]
    return tuple(points) if len(points) >= 3 else None


class NullDetector:
    name = "none"

    def detect(self, image_path, conf):
        return None


class LocalYoloDetector:
    """Ultralytics weights. Works with box models; seg models also give leaf outlines."""

    def __init__(self, weights):
        from ultralytics import YOLO  # imported here: torch is slow to load
        self.model = YOLO(str(weights))
        self.name = f"yolo:{weights.name}"

    def detect(self, image_path, conf):
        result = self.model(str(image_path), conf=conf, verbose=False)[0]
        boxes = result.boxes.xyxy.cpu().numpy()
        confs = result.boxes.conf.cpu().numpy()
        outlines = result.masks.xy if result.masks is not None else [()] * len(boxes)
        return [Detection(tuple(map(float, b)), float(c), _polygon(p))
                for b, c, p in zip(boxes, confs, outlines)]


class RoboflowDetector:
    """Runs your hosted Roboflow workflow. Images are sent to Roboflow."""

    def __init__(self):
        from inference_sdk import InferenceConfiguration, InferenceHTTPClient
        self.client = InferenceHTTPClient(
            api_url=config.ROBOFLOW_API_URL,
            api_key=os.environ["ROBOFLOW_API_KEY"],
        ).configure(InferenceConfiguration(api_key_transport="header"))
        self.name = f"roboflow:{config.ROBOFLOW_WORKFLOW}"

    def detect(self, image_path, conf):
        out = self.client.run_workflow(
            workspace_name=config.ROBOFLOW_WORKSPACE,
            workflow_id=config.ROBOFLOW_WORKFLOW,
            images={"image": str(image_path)},
            use_cache=True,
        )[0]
        preds = next((v["predictions"] for v in out.values()
                      if isinstance(v, dict) and "predictions" in v), None)
        if preds is None:
            raise KeyError(f"No predictions output in workflow result. Keys: {list(out)}")
        found = []
        for p in preds:
            if p["confidence"] < conf:
                continue
            # Roboflow boxes are centre x/y plus width/height.
            x, y, w, h = p["x"], p["y"], p["width"], p["height"]
            outline = _polygon((q["x"], q["y"]) for q in p.get("points", []))
            found.append(Detection((x - w / 2, y - h / 2, x + w / 2, y + h / 2), float(p["confidence"]), outline))
        return found


def load_detector():
    backend = config.DETECTOR_BACKEND
    weights_ok = config.YOLO_WEIGHTS.is_file() and config.YOLO_WEIGHTS.stat().st_size > 0
    if backend == "auto":
        # Never Roboflow implicitly: it uploads every photo.
        backend = "local" if weights_ok else "none"
    if backend == "local":
        if not weights_ok:
            raise FileNotFoundError(f"YOLO weights missing or empty: {config.YOLO_WEIGHTS}")
        return LocalYoloDetector(config.YOLO_WEIGHTS)
    if backend == "roboflow":
        return RoboflowDetector()
    return NullDetector()


# --- Classifiers ---------------------------------------------------------------
# classify(list of PIL images) -> list of (label, confidence or None, probs dict)

class StubClassifier:
    name = "stub"
    labels = config.CLASS_LABELS

    def classify(self, crops):
        return [(config.HEALTHY_LABEL, None, {}) for _ in crops]


class KerasClassifier:
    def __init__(self, model_path, labels_path, input_size):
        import tensorflow as tf  # imported here: TensorFlow is slow to load
        self.model = tf.keras.models.load_model(model_path)
        with open(labels_path, encoding="utf-8") as f:
            self.labels = json.load(f)
        self.size = input_size
        self.name = f"keras:{model_path.name}"

    def preprocess(self, img):
        # Keras' EfficientNet models rescale internally, so they expect raw
        # 0..255 RGB. If you trained with your own rescaling layer outside the
        # model, apply the same step here.
        return np.asarray(img.convert("RGB").resize((self.size, self.size)), dtype=np.float32)

    def classify(self, crops):
        if not crops:
            return []
        batch = np.stack([self.preprocess(c) for c in crops])
        out = self.model.predict(batch, verbose=0)
        if not np.allclose(out.sum(axis=1), 1.0, atol=1e-3):  # logits -> probabilities
            out = np.exp(out - out.max(axis=1, keepdims=True))
            out = out / out.sum(axis=1, keepdims=True)
        results = []
        for row in out:
            i = int(np.argmax(row))
            probs = {label: round(float(p), 4) for label, p in zip(self.labels, row)}
            results.append((self.labels[i], float(row[i]), probs))
        return results


def load_classifier():
    if config.CLASSIFIER_PATH.is_file() and config.LABELS_PATH.is_file():
        return KerasClassifier(config.CLASSIFIER_PATH, config.LABELS_PATH, config.CLASSIFIER_INPUT_SIZE)
    log.warning("No classifier at %s; using the stub (everything reads 'healthy').", config.CLASSIFIER_PATH)
    return StubClassifier()
