import logging
import os

from flask import Flask

import config
from . import db
from .jobs import Jobs
from .pipeline import Pipeline

LABEL_STYLES = {
    config.HEALTHY_LABEL: "ok",
    config.NO_PLANT_LABEL: "muted",
    "tip_burn": "warn",
    "nutrient_deficiency": "warn",
}


RUN_STATES = {"new": "Not analysed", "pending": "Queued", "error": "Error"}


def create_app(overrides=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("LETTUCE_SECRET_KEY", "dev-only-change-me"),
        DATA_DIR=config.DATA_DIR,
        DB_PATH=config.DB_PATH,
        MAX_CONTENT_LENGTH=25 * 1024 * 1024,
        INLINE_JOBS=False,      # tests set True to process uploads synchronously
        START_BACKGROUND=True,
    )
    app.config.update(overrides or {})

    os.makedirs(app.config["DATA_DIR"], exist_ok=True)
    db.init_db(app.config["DB_PATH"])
    app.teardown_appcontext(db.close_db)

    pipeline = app.config.pop("PIPELINE", None) or Pipeline(app.config["DATA_DIR"])
    app.jobs = Jobs(app.config["DB_PATH"], app.config["DATA_DIR"], pipeline,
                    inline=app.config["INLINE_JOBS"])
    # With the debug reloader, only the child process (WERKZEUG_RUN_MAIN) should run jobs.
    if app.config["START_BACKGROUND"] and (not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
        app.jobs.start()

    @app.template_filter("label_style")
    def label_style(label):
        return "muted" if label is None else LABEL_STYLES.get(label, "bad")

    @app.template_filter("pretty")
    def pretty(label):
        return (label or "-").replace("_", " ").capitalize()

    @app.template_filter("pct")
    def pct(value):
        return "-" if value is None else f"{value * 100:.0f}%"

    @app.template_filter("run_state")
    def run_state(cap):
        if cap["status"] in RUN_STATES:
            return RUN_STATES[cap["status"]]
        return "Growth only" if cap["run_kind"] == "auto" else "Analysed"

    @app.context_processor
    def inject_globals():
        return {"labels": config.CLASS_LABELS + [config.NO_PLANT_LABEL],
                "disease_conf": config.DISEASE_CONF}

    from .routes import bp
    app.register_blueprint(bp)
    return app
