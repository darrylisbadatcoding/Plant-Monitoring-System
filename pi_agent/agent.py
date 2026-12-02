"""Capture agent for the Raspberry Pi 5 + Camera Module 3.

Serves JPEG snapshots to the dashboard PC. It does no inference itself.

    GET /snapshot   -> full-resolution JPEG (autofocuses first)
    GET /health     -> JSON status

Environment variables (all optional):
    AGENT_HOST=0.0.0.0  AGENT_PORT=8000
    CAPTURE_WIDTH=2304  CAPTURE_HEIGHT=1296   (Camera Module 3 2x2-binned mode)
    LENS_POSITION=      fixed focus in dioptres (e.g. 2.5 = 40 cm); unset = autofocus each shot
    JPEG_QUALITY=92
"""
import io
import os
import threading
import time

from flask import Flask, Response, jsonify
from libcamera import controls
from picamera2 import Picamera2

WIDTH = int(os.environ.get("CAPTURE_WIDTH", 2304))
HEIGHT = int(os.environ.get("CAPTURE_HEIGHT", 1296))
LENS_POSITION = os.environ.get("LENS_POSITION")
JPEG_QUALITY = int(os.environ.get("JPEG_QUALITY", 92))

app = Flask(__name__)
started = time.time()
lock = threading.Lock()  # one capture at a time

picam2 = Picamera2()
picam2.configure(picam2.create_still_configuration(main={"size": (WIDTH, HEIGHT)}))
picam2.options["quality"] = JPEG_QUALITY
picam2.start()
if LENS_POSITION:
    # The camera never moves, so a fixed focus gives the most consistent images.
    picam2.set_controls({"AfMode": controls.AfModeEnum.Manual, "LensPosition": float(LENS_POSITION)})
else:
    picam2.set_controls({"AfMode": controls.AfModeEnum.Auto})
time.sleep(1.5)  # let exposure and white balance settle


@app.get("/snapshot")
def snapshot():
    with lock:
        if not LENS_POSITION:
            picam2.autofocus_cycle()
        buf = io.BytesIO()
        picam2.capture_file(buf, format="jpeg")
    return Response(buf.getvalue(), mimetype="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "camera": picam2.camera_properties.get("Model", "unknown"),
        "resolution": [WIDTH, HEIGHT],
        "focus": f"fixed {LENS_POSITION}" if LENS_POSITION else "autofocus",
        "uptime_s": int(time.time() - started),
    })


if __name__ == "__main__":
    app.run(host=os.environ.get("AGENT_HOST", "0.0.0.0"),
            port=int(os.environ.get("AGENT_PORT", 8000)), threaded=True)
