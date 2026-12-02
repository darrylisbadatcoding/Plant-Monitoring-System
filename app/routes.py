import csv
import io
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect,
                   render_template, request, send_from_directory, url_for)
from PIL import Image

import config
from . import capture, grid
from .growth import growth_series
from .schedule import parse_times
from .db import get_db, get_plots, get_settings, set_plot, set_settings

bp = Blueprint("main", __name__)
PER_PAGE = 24


def _slots(cap):
    return [int(s) for s in (cap["active_slots"] or "").split(",") if s]


def _image_size(rel):
    try:
        with Image.open(Path(current_app.config["DATA_DIR"]) / rel) as img:
            return img.size
    except OSError:
        return None


def _with_probs(row):
    d = dict(row)
    probs = json.loads(d.get("probs_json") or "{}")
    d["probs"] = sorted(probs.items(), key=lambda kv: kv[1], reverse=True)
    return d


def _plot_sections(conn, cap):
    """For each plot in a capture: its cell crop, its result row and its leaves."""
    results = {r["slot"]: r for r in conn.execute(
        "SELECT * FROM plot_results WHERE capture_id = ?", (cap["id"],))}
    leaves = {}
    for row in conn.execute(
            "SELECT l.*, r.slot FROM leaves l JOIN plot_results r ON r.id = l.plot_result_id "
            "WHERE r.capture_id = ? ORDER BY l.idx", (cap["id"],)):
        leaves.setdefault(row["slot"], []).append(_with_probs(row))
    sections = []
    for slot in _slots(cap):
        rel = capture.cell_crop_rel(cap["id"], cap["image_path"], slot)
        sections.append({"slot": slot, "cell_crop": rel, "size": _image_size(rel),
                         "result": results.get(slot), "leaves": leaves.get(slot, [])})
    return sections


def _latest_results(conn):
    """Per plot: the newest result of any run (growth) and of a full run (disease)."""
    out = {}
    for slot in config.SLOTS:
        base = ("SELECT r.*, c.taken_at FROM plot_results r JOIN captures c ON c.id = r.capture_id "
                "WHERE r.slot = ? AND r.planted_on = (SELECT planted_on FROM plots WHERE slot = ?) ")
        out[slot] = {
            "growth": conn.execute(base + "AND r.coverage IS NOT NULL AND r.leaf_count > 0 "
                                   "ORDER BY c.id DESC LIMIT 1", (slot, slot)).fetchone(),
            "disease": conn.execute(base + "AND r.plot_label IS NOT NULL ORDER BY c.id DESC LIMIT 1", (slot, slot)).fetchone(),
        }
    return out


def _default_conf(conn):
    return float(get_settings(conn)["default_mask_conf"])


def _storage(conn):
    data_dir = Path(current_app.config["DATA_DIR"])
    size = sum(f.stat().st_size for folder in ("images", "crops") for f in (data_dir / folder).rglob("*.jpg"))
    return {"captures": conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0], "mb": size / 1e6}


def _back(default):
    target = request.form.get("next") or request.args.get("next")
    return redirect(target if target and target.startswith("/") else default)


# --- Pages ---------------------------------------------------------------------

@bp.route("/")
def overview():
    conn = get_db()
    latest = conn.execute("SELECT * FROM captures ORDER BY id DESC LIMIT 1").fetchone()
    pending = conn.execute("SELECT COUNT(*) FROM captures WHERE status = 'pending'").fetchone()[0]
    settings = get_settings(conn)
    return render_template(
        "overview.html",
        latest=latest,
        sections=_plot_sections(conn, latest) if latest else [],
        cells=grid.grid_fractions(settings),
        pending=pending,
        settings=settings,
        plots=get_plots(conn),
        latest_results=_latest_results(conn),
        last_error=current_app.jobs.last_error,
    )


@bp.route("/captures")
def gallery():
    conn = get_db()
    label = request.args.get("label", "")
    slot = request.args.get("slot", type=int)
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    page = max(request.args.get("page", 1, type=int), 1)

    where, params = ["1 = 1"], []
    if date_from:
        where.append("c.taken_at >= ?")
        params.append(date_from)
    if date_to:
        where.append("c.taken_at < ?")
        params.append((datetime.fromisoformat(date_to) + timedelta(days=1)).date().isoformat())
    if slot:
        where.append("(',' || c.active_slots || ',') LIKE ?")
        params.append(f"%,{slot},%")
    if label:
        sub, sub_params = "r.capture_id = c.id AND r.plot_label = ?", [label]
        if slot:
            sub += " AND r.slot = ?"
            sub_params.append(slot)
        where.append(f"EXISTS (SELECT 1 FROM plot_results r WHERE {sub})")
        params += sub_params

    sql_where = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM captures c WHERE {sql_where}", params).fetchone()[0]
    captures = conn.execute(
        f"SELECT c.* FROM captures c WHERE {sql_where} ORDER BY c.id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, (page - 1) * PER_PAGE]).fetchall()

    result_map = {}
    if captures:
        ids = [c["id"] for c in captures]
        marks = ",".join("?" * len(ids))
        for r in conn.execute(
                f"SELECT capture_id, slot, plot_label FROM plot_results WHERE capture_id IN ({marks})", ids):
            result_map.setdefault(r["capture_id"], {})[r["slot"]] = r["plot_label"]

    return render_template(
        "gallery.html", captures=captures, result_map=result_map, page=page,
        storage=_storage(conn), default_conf=_default_conf(conn),
        pages=max((total + PER_PAGE - 1) // PER_PAGE, 1), total=total,
        filters={"label": label, "slot": slot or "", "from": date_from, "to": date_to},
    )


@bp.route("/captures/<int:capture_id>")
def capture_detail(capture_id):
    conn = get_db()
    cap = conn.execute("SELECT * FROM captures WHERE id = ?", (capture_id,)).fetchone()
    if cap is None:
        abort(404)
    prev_id = conn.execute("SELECT MAX(id) FROM captures WHERE id < ?", (capture_id,)).fetchone()[0]
    next_id = conn.execute("SELECT MIN(id) FROM captures WHERE id > ?", (capture_id,)).fetchone()[0]
    return render_template(
        "capture_detail.html", cap=cap, sections=_plot_sections(conn, cap), default_conf=_default_conf(conn),
        cells=grid.grid_fractions(get_settings(conn)), prev_id=prev_id, next_id=next_id,
    )


@bp.route("/plots/<int:slot>")
def plot_page(slot):
    if slot not in config.SLOTS:
        abort(404)
    conn = get_db()
    plot = conn.execute("SELECT * FROM plots WHERE slot = ?", (slot,)).fetchone()
    rows = conn.execute(
        "SELECT c.*, r.plot_label, r.leaf_count, r.diseased_count, r.coverage FROM captures c "
        "LEFT JOIN plot_results r ON r.capture_id = c.id AND r.slot = ? "
        "WHERE (',' || c.active_slots || ',') LIKE ? ORDER BY c.id DESC LIMIT 60", (slot, f"%,{slot},%"))
    timeline = [dict(row, cell_crop=capture.cell_crop_rel(row["id"], row["image_path"], slot)) for row in rows]
    return render_template("plot.html", slot=slot, plot=plot, timeline=timeline,
                           day=(date.today() - date.fromisoformat(plot["planted_on"])).days)


@bp.route("/settings", methods=["GET", "POST"])
def settings_page():
    conn = get_db()
    if request.method == "POST":
        values = {k: request.form.get(k, "").strip() for k in config.DEFAULT_SETTINGS}
        error = grid.validate(values)
        try:
            values["capture_times"] = ",".join(t.strftime("%H:%M") for t in parse_times(values["capture_times"]))
        except ValueError as exc:
            error = f"Capture times: {exc}"
        try:
            conf = float(values["default_mask_conf"])
        except ValueError:
            conf = None
        if conf is None or not config.MASK_CONF_MIN <= conf <= config.MASK_CONF_MAX:
            error = f"Default confidence must be between {config.MASK_CONF_MIN} and {config.MASK_CONF_MAX}."
        if not values["pi_url"].startswith(("http://", "https://")):
            error = "Pi URL must start with http:// or https://"
        if error:
            flash(error, "error")
        else:
            set_settings(conn, values)
            flash("Settings saved.", "ok")
        return redirect(url_for("main.settings_page"))

    settings = get_settings(conn)
    try:
        pi = {"ok": True, **capture.pi_health(settings["pi_url"], timeout=2)}
    except capture.CaptureError as exc:
        pi = {"ok": False, "error": str(exc)}
    latest = conn.execute("SELECT * FROM captures ORDER BY id DESC LIMIT 1").fetchone()
    return render_template(
        "settings.html", settings=settings, pi=pi, latest=latest,
        cells=grid.grid_fractions(settings), models=current_app.jobs.pipeline.status(),
        config=config,
    )


# --- Actions -------------------------------------------------------------------

@bp.post("/capture")
def capture_now():
    try:
        capture_id = current_app.jobs.capture_from_pi(get_db())
    except capture.CaptureError as exc:
        flash(str(exc), "error")
        return _back(url_for("main.overview"))
    flash("Snapshot taken. Measuring leaf growth...", "ok")
    return redirect(url_for("main.capture_detail", capture_id=capture_id))


@bp.post("/plots/<int:slot>/in-use")
def set_plot_in_use(slot):
    if slot not in config.SLOTS:
        abort(404)
    value = request.form.get("in_use")
    if value not in ("0", "1"):
        abort(400)
    set_plot(get_db(), slot, value == "1")
    flash(f"Plot {slot} marked {'in use' if value == '1' else 'empty'}.", "ok")
    return _back(url_for("main.overview"))


@bp.post("/upload")
def upload():
    file = request.files.get("image")
    if not file or not file.filename:
        flash("Choose an image to upload.", "error")
        return _back(url_for("main.overview"))
    try:
        capture_id = capture.store_capture(get_db(), current_app.config["DATA_DIR"], file.read(), "upload")
    except capture.CaptureError as exc:
        flash(str(exc), "error")
        return _back(url_for("main.overview"))
    flash("Image stored. Select it and run the pipeline to analyse it.", "ok")
    return redirect(url_for("main.capture_detail", capture_id=capture_id))


@bp.post("/pipeline/run")
def run_pipeline():
    """Run both stages on the selected captures with the user's stage-1 threshold."""
    try:
        ids = [int(v) for v in request.form.getlist("capture_ids")]
    except ValueError:
        ids = None
    try:
        mask_conf = float(request.form.get("mask_conf", ""))
    except ValueError:
        mask_conf = None
    if not ids:
        flash("Select at least one image to run the pipeline on.", "error")
    elif mask_conf is None or not config.MASK_CONF_MIN <= mask_conf <= config.MASK_CONF_MAX:
        flash(f"Confidence must be between {config.MASK_CONF_MIN} and {config.MASK_CONF_MAX}.", "error")
    else:
        queued = current_app.jobs.queue_run(get_db(), ids, mask_conf, "manual")
        skipped = len(ids) - queued
        flash(f"Queued {queued} image(s) at {mask_conf:.0%} leaf confidence"
              + (f"; {skipped} already queued or missing." if skipped else "."), "ok")
    return _back(url_for("main.gallery"))


@bp.post("/captures/<int:capture_id>/delete")
def delete_capture(capture_id):
    conn = get_db()
    if conn.execute("SELECT 1 FROM captures WHERE id = ?", (capture_id,)).fetchone() is None:
        abort(404)
    files = capture.capture_files(conn, capture_id)
    with conn:
        conn.execute("DELETE FROM captures WHERE id = ?", (capture_id,))
    data_dir = Path(current_app.config["DATA_DIR"])
    for rel in files:
        (data_dir / rel).unlink(missing_ok=True)
    flash(f"Deleted capture #{capture_id}.", "ok")
    return redirect(url_for("main.gallery"))


# --- Data ----------------------------------------------------------------------

@bp.route("/media/<path:filename>")
def media(filename):
    if filename.split("/", 1)[0] not in ("images", "crops"):   # never the database
        abort(404)
    return send_from_directory(current_app.config["DATA_DIR"], filename)


@bp.route("/api/plots/<int:slot>/growth")
def api_plot_growth(slot):
    if slot not in config.SLOTS:
        abort(404)
    return jsonify(growth_series(get_db(), slot))


@bp.route("/api/queue")
def api_queue():
    pending = get_db().execute("SELECT COUNT(*) FROM captures WHERE status = 'pending'").fetchone()[0]
    return jsonify({"pending": pending})


@bp.route("/api/captures/<int:capture_id>/status")
def api_capture_status(capture_id):
    row = get_db().execute("SELECT status, error FROM captures WHERE id = ?", (capture_id,)).fetchone()
    if row is None:
        abort(404)
    return jsonify(dict(row))


@bp.route("/export/leaves.csv")
def export_leaves():
    """One row per classified leaf with its parent plant, for building training data."""
    rows = get_db().execute(
        "SELECT c.id, c.taken_at, r.slot, r.planted_on, l.idx, l.x1, l.y1, l.x2, l.y2, l.det_conf, "
        "l.crop_path, l.label, l.confidence FROM leaves l "
        "JOIN plot_results r ON r.id = l.plot_result_id JOIN captures c ON c.id = r.capture_id "
        "WHERE l.crop_path IS NOT NULL ORDER BY c.id, r.slot, l.idx")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["capture_id", "taken_at", "plot", "planted_on", "leaf", "x1", "y1", "x2", "y2",
                     "det_conf", "crop_path", "label", "confidence"])
    writer.writerows(tuple(r) for r in rows)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=lettuce_leaves.csv"})
