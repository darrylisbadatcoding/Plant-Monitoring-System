"""Growth measurement: how much of a plot's cell crop is covered by leaves."""
from datetime import datetime

from PIL import Image, ImageDraw

CANVAS = 256  # long side of the drawing canvas; plenty for a percentage


def coverage_of(detections, width, height):
    """Fraction (0..1) of a width x height crop covered by the union of the leaves.

    Uses each leaf's outline when the model gives one, otherwise its box.
    """
    if not detections:
        return 0.0
    scale = CANVAS / max(width, height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    canvas = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(canvas)
    for d in detections:
        if d.polygon:
            draw.polygon([(x * scale, y * scale) for x, y in d.polygon], fill=255)
        else:
            x1, y1, x2, y2 = d.box
            draw.rectangle([x1 * scale, y1 * scale, x2 * scale - 1, y2 * scale - 1], fill=255)
    return 1 - canvas.histogram()[0] / (w * h)


def growth_series(conn, slot):
    """Leaf coverage over time for the plant currently in a plot, oldest first.

    Only the current planting (planted_on) is included. Runs where no leaf
    passed the threshold, or that had no detector, are left out rather than
    charted as zero growth.
    """
    rows = conn.execute(
        "SELECT c.taken_at, r.coverage, r.leaf_count, p.planted_on FROM plot_results r "
        "JOIN captures c ON c.id = r.capture_id JOIN plots p ON p.slot = r.slot "
        "WHERE r.slot = ? AND r.planted_on = p.planted_on AND c.taken_at >= r.planted_on "
        "AND r.coverage IS NOT NULL AND r.leaf_count > 0 "
        "ORDER BY c.taken_at", (slot,))
    series = []
    for row in rows:
        elapsed = datetime.fromisoformat(row["taken_at"]) - datetime.fromisoformat(row["planted_on"])
        series.append({"taken_at": row["taken_at"], "days": round(elapsed.total_seconds() / 86400, 2),
                       "coverage": row["coverage"], "leaf_count": row["leaf_count"]})
    return series
