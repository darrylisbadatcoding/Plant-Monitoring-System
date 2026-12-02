"""Stand-in for the Pi agent, for developing the dashboard without the Pi.

Serves the images in a folder in rotation, or a generated test pattern when
the folder is empty. Same endpoints as agent.py.

    python pi_agent/fake_agent.py --images path/to/sample_photos
Then set the dashboard's Pi URL to http://127.0.0.1:8000
"""
import argparse
import io
import itertools
import time
from pathlib import Path

from flask import Flask, Response, jsonify
from PIL import Image, ImageDraw

app = Flask(__name__)
started = time.time()
images = iter(())


def test_pattern():
    img = Image.new("RGB", (1600, 1200), (92, 64, 44))
    draw = ImageDraw.Draw(img)
    for i, (cx, cy) in enumerate([(400, 300), (1200, 300), (400, 900), (1200, 900)]):
        r = 170 + 20 * i
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(70, 160 - 15 * i, 60))
    draw.text((20, 20), time.strftime("%Y-%m-%d %H:%M:%S"), fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


@app.get("/snapshot")
def snapshot():
    path = next(images, None)
    data = path.read_bytes() if path else test_pattern()
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    return jsonify({"status": "ok", "camera": "fake", "resolution": [1600, 1200],
                    "focus": "n/a", "uptime_s": int(time.time() - started)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=Path, help="folder of .jpg/.png to serve in rotation")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.images:
        files = sorted(p for p in args.images.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
        if files:
            images = itertools.cycle(files)
    app.run(host="127.0.0.1", port=args.port)
