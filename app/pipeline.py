"""Plot crops -> stage 1 leaf detection -> leaf crops -> stage 2 disease classification -> results.

Every leaf row points at a plot_results row, which records the capture, the
plot (slot) and the plant's planted_on date: that is how a leaf maps back to
its parent plant.
"""
import json
import logging
import threading
from collections import Counter
from pathlib import Path

from PIL import Image

import config
from . import inference
from .capture import cell_crop_rel, leaf_crop_rel
from .db import get_plots, get_settings
from .growth import coverage_of
from .inference import Detection

log = logging.getLogger(__name__)


def summarise_leaves(results):
    """(label, confidence) per leaf -> (plot_label, diseased_count).

    A leaf is diseased when it is not healthy and the classifier is at least
    DISEASE_CONF sure. The plot takes the most common disease (ties go to the
    one with the more confident leaf), else healthy; no leaves means no_plant.
    """
    if not results:
        return config.NO_PLANT_LABEL, 0
    diseased = [(label, conf) for label, conf in results
                if label != config.HEALTHY_LABEL and conf is not None and conf >= config.DISEASE_CONF]
    if not diseased:
        return config.HEALTHY_LABEL, 0
    counts = Counter(label for label, _ in diseased)
    top = max(counts, key=lambda label: (counts[label], max(c for l, c in diseased if l == label)))
    return top, len(diseased)


class Pipeline:
    def __init__(self, data_dir, detector=None, classifier=None):
        self.data_dir = Path(data_dir)
        self._detector = detector
        self._classifier = classifier
        self._lock = threading.Lock()

    # Models load on first use so the web server starts instantly.
    @property
    def detector(self):
        if self._detector is None:
            self._detector = inference.load_detector()
        return self._detector

    @property
    def classifier(self):
        if self._classifier is None:
            self._classifier = inference.load_classifier()
        return self._classifier

    def status(self):
        return {
            "detector": self._detector.name if self._detector else "not loaded yet",
            "classifier": self._classifier.name if self._classifier else "not loaded yet",
        }

    def process(self, conn, capture_id):
        with self._lock:
            try:
                self._process(conn, capture_id)
            except Exception as exc:
                log.exception("Processing capture %s failed", capture_id)
                with conn:
                    conn.execute("UPDATE captures SET status = 'error', error = ? WHERE id = ?",
                                 (f"{type(exc).__name__}: {exc}", capture_id))

    def _process(self, conn, capture_id):
        cap = conn.execute("SELECT * FROM captures WHERE id = ?", (capture_id,)).fetchone()
        mask_conf = cap["mask_conf"]
        if mask_conf is None:
            mask_conf = float(get_settings(conn)["default_mask_conf"])
        full = cap["run_kind"] != "auto"   # auto = growth only: stage 1, no files
        # The plant in each plot when the photo was taken, so re-runs after a
        # replant still credit the old plant. Older captures fall back to now.
        planted = {p["slot"]: p["planted_on"] for p in get_plots(conn)}
        planted.update({int(k): v for k, v in json.loads(cap["plantings"] or "{}").items()})
        slots = [int(s) for s in (cap["active_slots"] or "").split(",") if s]

        plots = []
        for slot in slots:
            cell_path = self.data_dir / cell_crop_rel(capture_id, cap["image_path"], slot)
            cell = Image.open(cell_path).convert("RGB")
            found = self.detector.detect(cell_path, config.DETECTION_FLOOR)
            if found is None:
                # No detector: the whole plot is one "leaf", so the classifier still runs.
                kept = [Detection((0, 0, cell.width, cell.height), None)]
                plot = {"leaf_count": None, "coverage": None, "best_rejected_conf": None}
            else:
                kept = [d for d in found if d.conf >= mask_conf]
                rejected = [d.conf for d in found if d.conf < mask_conf]
                plot = {"leaf_count": len(kept), "coverage": coverage_of(kept, cell.width, cell.height),
                        "best_rejected_conf": max(rejected, default=None)}
            plot.update(slot=slot, cell=cell, kept=kept)
            plots.append(plot)

        crops, owners = [], []
        if full:
            for plot in plots:
                for idx, d in enumerate(plot["kept"], start=1):
                    crops.append(plot["cell"].crop(_padded(d.box, plot["cell"].width, plot["cell"].height)))
                    owners.append((plot, idx))
        labels = dict(zip(((id(p), i) for p, i in owners), self.classifier.classify(crops))) if crops else {}

        old_files = {row[0] for row in conn.execute(
            "SELECT l.crop_path FROM leaves l JOIN plot_results r ON r.id = l.plot_result_id "
            "WHERE r.capture_id = ? AND l.crop_path IS NOT NULL", (capture_id,))}
        new_files = set()
        for (plot, idx), crop in zip(owners, crops):
            rel = leaf_crop_rel(capture_id, cap["image_path"], plot["slot"], idx)
            (self.data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            crop.save(self.data_dir / rel, "JPEG", quality=92)
            new_files.add(rel)

        with conn:
            conn.execute("DELETE FROM plot_results WHERE capture_id = ?", (capture_id,))  # re-runs
            for plot in plots:
                leaf_results = [labels.get((id(plot), i)) for i in range(1, len(plot["kept"]) + 1)]
                if full:
                    plot_label, diseased = summarise_leaves([(r[0], r[1]) for r in leaf_results])
                else:
                    plot_label = diseased = None
                result_id = conn.execute(
                    "INSERT INTO plot_results(capture_id, slot, planted_on, leaf_count, coverage, "
                    "diseased_count, plot_label, best_rejected_conf) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (capture_id, plot["slot"], planted[plot["slot"]], plot["leaf_count"], plot["coverage"],
                     diseased, plot_label, plot["best_rejected_conf"]),
                ).lastrowid
                for idx, (d, res) in enumerate(zip(plot["kept"], leaf_results), start=1):
                    label, conf, probs = res if res else (None, None, None)
                    conn.execute(
                        "INSERT INTO leaves(plot_result_id, idx, x1, y1, x2, y2, det_conf, crop_path, "
                        "label, confidence, probs_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (result_id, idx, *d.box, d.conf,
                         leaf_crop_rel(capture_id, cap["image_path"], plot["slot"], idx) if full else None,
                         label, conf, json.dumps(probs) if probs is not None else None),
                    )
            conn.execute("UPDATE captures SET status = 'done', error = NULL WHERE id = ?", (capture_id,))

        for rel in old_files - new_files:
            (self.data_dir / rel).unlink(missing_ok=True)


def _padded(box, width, height, pad=config.CROP_PADDING):
    x1, y1, x2, y2 = box
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    return (max(0, int(x1 - px)), max(0, int(y1 - py)),
            min(width, int(x2 + px)), min(height, int(y2 + py)))
