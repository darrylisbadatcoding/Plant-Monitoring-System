"""Background work: one worker thread runs the models, one timer drives the schedule.

The models are not thread-safe and are slow to load, so every run (growth-only
after a capture, the weekly check, or a user's selection) goes through a
single queue and is processed in order. All scheduling decisions live in
tick(), which takes the time as an argument so it can be tested.
"""
import logging
import queue
import threading
from datetime import datetime, timedelta

import config
from . import capture
from .db import connect, get_settings, set_settings
from .schedule import due_capture, parse_times, weekly_due

log = logging.getLogger(__name__)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


class Jobs:
    def __init__(self, db_path, data_dir, pipeline, inline=False):
        self.db_path = db_path
        self.data_dir = data_dir
        self.pipeline = pipeline
        self.inline = inline  # process synchronously (tests)
        self.queue = queue.Queue()
        self.last_error = None
        self._attempts = {}   # scheduled datetime -> last attempt, for retry throttling
        self._stop = threading.Event()

    def start(self):
        self.requeue_pending()
        threading.Thread(target=self._work, name="inference-worker", daemon=True).start()
        threading.Thread(target=self._schedule, name="capture-scheduler", daemon=True).start()

    def submit(self, capture_id):
        if self.inline:
            conn = connect(self.db_path)
            try:
                self.run_one(conn, capture_id)
            finally:
                conn.close()
        else:
            self.queue.put(capture_id)

    def run_one(self, conn, capture_id):
        """Process one capture; never let an error stop the worker."""
        try:
            self.pipeline.process(conn, capture_id)
        except Exception:
            log.exception("Run for capture %s failed", capture_id)

    def requeue_pending(self):
        """Queue again any run left pending when the app last stopped. Returns how many."""
        conn = connect(self.db_path)
        try:
            ids = [row[0] for row in conn.execute(
                "SELECT id FROM captures WHERE status = 'pending' ORDER BY queued_at, id")]
        finally:
            conn.close()
        for capture_id in ids:
            self.submit(capture_id)
        return len(ids)

    def queue_run(self, conn, capture_ids, mask_conf, run_kind, now=None):
        """Queue captures for the pipeline. Skips unknown and already-queued ones.

        run_kind "auto" measures growth only; "manual" and "weekly" also classify leaves.
        """
        queued_at = _iso(now or datetime.now())
        queued = []
        with conn:
            for capture_id in capture_ids:
                cur = conn.execute(
                    "UPDATE captures SET status = 'pending', run_kind = ?, mask_conf = ?, queued_at = ?, "
                    "error = NULL WHERE id = ? AND status != 'pending'",
                    (run_kind, mask_conf, queued_at, capture_id))
                if cur.rowcount:
                    queued.append(capture_id)
        for capture_id in queued:
            self.submit(capture_id)
        return len(queued)

    def capture_from_pi(self, conn, now=None):
        """Fetch one snapshot, store it and queue a growth-only run. Raises CaptureError."""
        capture.require_active_plots(conn)  # before contacting the Pi
        settings = get_settings(conn)
        image = capture.fetch_snapshot(settings["pi_url"])
        capture_id = capture.store_capture(conn, self.data_dir, image, "pi", taken_at=now)
        self.queue_run(conn, [capture_id], float(settings["default_mask_conf"]), "auto", now=now)
        return capture_id

    def tick(self, conn, now):
        """Take a scheduled capture and queue the weekly check when they are due."""
        settings = get_settings(conn)
        try:
            times = parse_times(settings["capture_times"])
        except ValueError as exc:
            log.warning("Bad capture_times setting: %s", exc)
            times = []

        last = conn.execute("SELECT MAX(taken_at) FROM captures WHERE source = 'pi'").fetchone()[0]
        due = due_capture(now, times, datetime.fromisoformat(last) if last else None, config.CAPTURE_GRACE_MIN)
        tried = self._attempts.get(due)
        if due and (tried is None or now - tried >= timedelta(minutes=config.CAPTURE_RETRY_MIN)):
            self._attempts[due] = now
            try:
                self.capture_from_pi(conn, now=now)
                self.last_error = None
            except capture.NoActivePlots:
                log.info("Scheduled capture at %s skipped: no plot in use", due)
            except capture.CaptureError as exc:
                self.last_error = str(exc)
                log.warning("Scheduled capture at %s failed: %s", due, exc)

        # The weekly clock lives in settings, not on a capture row: a user re-running
        # that capture must not make the weekly check look overdue.
        last_weekly = settings.get("last_weekly_run")
        if weekly_due(now, datetime.fromisoformat(last_weekly) if last_weekly else None, config.WEEKLY_RUN_DAYS):
            latest = conn.execute(
                "SELECT id, status, run_kind FROM captures WHERE source = 'pi' AND status != 'pending' "
                "ORDER BY id DESC LIMIT 1").fetchone()
            if latest:
                already_full = latest["status"] == "done" and latest["run_kind"] in ("manual", "weekly")
                if not already_full:   # keep a user's own full run on the newest photo
                    self.queue_run(conn, [latest["id"]], float(settings["default_mask_conf"]), "weekly", now=now)
                set_settings(conn, {"last_weekly_run": _iso(now)})

    def _work(self):
        conn = connect(self.db_path)
        while not self._stop.is_set():
            self.run_one(conn, self.queue.get())

    def _schedule(self):
        conn = connect(self.db_path)
        while not self._stop.wait(15):
            try:
                self.tick(conn, datetime.now())
            except Exception:
                log.exception("Scheduler tick failed")
