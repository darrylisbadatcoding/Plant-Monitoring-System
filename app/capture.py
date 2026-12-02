"""Getting images: pulling snapshots from the Pi agent, or accepting uploads."""
import io
import json
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image, ImageOps

from . import grid
from .db import active_slots, get_plots, get_settings


class CaptureError(Exception):
    pass


class NoActivePlots(CaptureError):
    pass


def fetch_snapshot(pi_url, timeout=30):
    try:
        resp = requests.get(f"{pi_url.rstrip('/')}/snapshot", timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise CaptureError(f"Could not get a snapshot from the Pi at {pi_url}: {exc}") from exc
    if not resp.headers.get("Content-Type", "").startswith("image/"):
        raise CaptureError(f"Pi returned {resp.headers.get('Content-Type')!r}, expected an image.")
    return resp.content


def pi_health(pi_url, timeout=5):
    """Return the agent's /health JSON, or raise CaptureError."""
    try:
        resp = requests.get(f"{pi_url.rstrip('/')}/health", timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise CaptureError(str(exc)) from exc


def _date_dir(image_rel):
    return image_rel.split("/")[1]  # images/<YYYY-MM-DD>/<file>


def cell_crop_rel(capture_id, image_rel, slot):
    return f"crops/cells/{_date_dir(image_rel)}/{capture_id}_plot{slot}.jpg"


def leaf_crop_rel(capture_id, image_rel, slot, idx):
    return f"crops/leaves/{_date_dir(image_rel)}/{capture_id}_plot{slot}_leaf{idx}.jpg"


def capture_files(conn, capture_id):
    """Every file belonging to a capture: full frame, cell crops and leaf crops."""
    cap = conn.execute("SELECT image_path, active_slots FROM captures WHERE id = ?", (capture_id,)).fetchone()
    if cap is None:
        return []
    slots = [int(s) for s in (cap["active_slots"] or "").split(",") if s]
    leaves = conn.execute(
        "SELECT l.crop_path FROM leaves l JOIN plot_results r ON r.id = l.plot_result_id "
        "WHERE r.capture_id = ? AND l.crop_path IS NOT NULL", (capture_id,))
    return ([cap["image_path"]] + [cell_crop_rel(capture_id, cap["image_path"], s) for s in slots]
            + [row[0] for row in leaves])


def require_active_plots(conn):
    """The in-use plots, or NoActivePlots when there are none."""
    slots = active_slots(conn)
    if not slots:
        raise NoActivePlots("No plot is marked in use. Mark at least one plot as in use first.")
    return slots


def store_capture(conn, data_dir, image_bytes, source, taken_at=None):
    """Save the full frame and one crop per in-use plot; return the new capture id.

    taken_at defaults to now; the scheduler passes its own clock.
    """
    slots = require_active_plots(conn)
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(image_bytes))).convert("RGB")
    except Exception as exc:
        raise CaptureError(f"Not a readable image: {exc}") from exc

    stamp = taken_at or datetime.now()
    rel = (Path("images") / stamp.strftime("%Y-%m-%d") / f"{stamp:%H%M%S_%f}_{source}.jpg").as_posix()
    path = Path(data_dir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=92)

    with conn:
        capture_id = conn.execute(
            "INSERT INTO captures(taken_at, image_path, width, height, source, status, active_slots, plantings) "
            "VALUES (?, ?, ?, ?, ?, 'new', ?, ?)",
            (stamp.isoformat(timespec="seconds"), rel, img.width, img.height, source, ",".join(map(str, slots)),
             json.dumps({str(p["slot"]): p["planted_on"] for p in get_plots(conn) if p["slot"] in slots})),
        ).lastrowid

    cells = grid.grid_pixels(get_settings(conn), img.width, img.height)
    for slot in slots:
        crop_path = Path(data_dir) / cell_crop_rel(capture_id, rel, slot)
        crop_path.parent.mkdir(parents=True, exist_ok=True)
        img.crop(tuple(round(v) for v in cells[slot])).save(crop_path, "JPEG", quality=92)
    return capture_id
