"""Stand-in models. Leaf boxes are in the 400x400 cell crops of the conftest tray image."""
import re

from app.inference import Detection

LEAVES = {
    1: [Detection((20, 20, 180, 180), 0.90), Detection((200, 200, 380, 380), 0.70)],
    2: [Detection((50, 50, 250, 250), 0.80), Detection((260, 260, 300, 300), 0.30)],
    3: [Detection((100, 100, 200, 200), 0.30)],
    4: [Detection((0, 0, 200, 200), 0.95, polygon=((0, 0), (200, 0), (200, 200), (0, 200)))],
}


class FakeDetector:
    name = "fake-leaf-detector"

    def __init__(self):
        self.calls = []

    def detect(self, image_path, conf):
        self.calls.append(conf)
        slot = int(re.search(r"_plot(\d)", str(image_path)).group(1))
        return [d for d in LEAVES[slot] if d.conf >= conf]


class FakeClassifier:
    """Returns the queued (label, confidence) pairs in order, then healthy at 0.97."""
    name = "fake-classifier"

    def __init__(self, results=None):
        self.results = list(results or [])

    def classify(self, crops):
        out = []
        for _ in crops:
            label, conf = self.results.pop(0) if self.results else ("healthy", 0.97)
            out.append((label, conf, {label: conf}))
        return out
