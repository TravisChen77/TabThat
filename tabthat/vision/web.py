"""Local browser interface to the hand tracker."""

import json
import subprocess
import tempfile
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

import cv2
import imageio_ffmpeg
import numpy as np
from flask import Flask, Response, abort, request, send_file

from tabthat.vision import tracker as vision
from tabthat.vision.calibration import wire_bounds

WEB = Path(__file__).resolve().parents[2] / "web"
app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=512 * 1024**2, TRUSTED_HOSTS=["localhost", "127.0.0.1"]
)
storage = tempfile.TemporaryDirectory(prefix="tabthat-")
root = Path(storage.name)
worker = Lock()


@app.before_request
def local_only():
    if request.method == "POST" and request.headers.get("X-TabThat") != "vision":
        abort(403)


@app.get("/")
def home():
    return send_file(WEB / "vision.html")


@app.get("/calibration.js")
def calibration_script():
    return send_file(WEB / "calibration.js")


@app.post("/upload")
def upload():
    key = uuid4()
    folder = root / str(key)
    folder.mkdir()
    source = folder / "input.video"
    request.files["video"].save(source)
    cap = cv2.VideoCapture(str(source))
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
    try:
        # Keep the calibration image in the decoded video's original pixels.
        ok, frame = cap.read()
        if not ok or not cv2.imwrite(str(folder / "frame.png"), frame):
            return {"error": "Cannot decode the first frame. Try an H.264 MP4."}, 400
        return {
            "id": str(key),
            "frames": max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT))),
        }
    finally:
        cap.release()


@app.get("/files/<uuid:key>/<name>")
def files(key, name):
    path = root / str(key) / name
    if (
        name
        not in {"frame.png", "annotated.mp4", "predictions.jsonl", "calibration.json"}
        or not path.is_file()
    ):
        abort(404)
    return send_file(
        path, as_attachment=name.endswith(("jsonl", "json")), conditional=True
    )


@app.get("/frame/<uuid:key>/<int:index>")
def calibration_frame(key, index):
    source = root / str(key) / "input.video"
    if not source.is_file():
        abort(404)
    cap = cv2.VideoCapture(str(source))
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
    try:
        if index >= cap.get(cv2.CAP_PROP_FRAME_COUNT):
            abort(404)
        cap.set(cv2.CAP_PROP_POS_FRAMES, index)
        ok, frame = cap.read()
        if not ok:
            abort(404)
        return Response(cv2.imencode(".png", frame)[1].tobytes(), mimetype="image/png")
    finally:
        cap.release()


@app.post("/analyze/<uuid:key>")
def analyze(key):
    source = root / str(key) / "input.video"
    if not source.is_file():
        abort(404)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "corners" not in body or "frets" not in body:
        return {"error": "Calibration requires four corners and two fret numbers."}, 400
    start_frame = body.get("start_frame", 0)
    if type(start_frame) is not int or start_frame < 0:
        return {"error": "Choose an available calibration frame."}, 400
    try:
        wire_bounds(body)
    except ValueError as error:
        return {"error": str(error)}, 400
    corners = body["corners"]
    limit = float(np.finfo(np.float32).max)
    if (
        not isinstance(corners, list)
        or len(corners) != 4
        or any(
            not isinstance(point, list)
            or len(point) != 2
            or any(
                type(value) not in (int, float) or not -limit <= value <= limit
                for value in point
            )
            for point in corners
        )
    ):
        return {
            "error": "Click four calibration corners with valid x and y coordinates."
        }, 400
    if not cv2.isContourConvex(np.float32(corners)):
        return {
            "error": "Calibration corners must form a convex quadrilateral. Check the click order."
        }, 400
    rid = uuid4()
    folder = root / str(rid)
    folder.mkdir()
    calibration = folder / "calibration.json"
    # Pass the browser clicks through unchanged. vision.run scales its own copy.
    calibration.write_text(
        json.dumps(dict(frets=body["frets"], corners=corners, first_string=6,
                        calibration_mode=body.get("calibration_mode", "wires"),
                        start_frame=start_frame, auto_orient=True))
    )
    prefix = folder / "predictions"
    try:
        with worker:
            vision.run(
                SimpleNamespace(
                    video=source,
                    out=prefix,
                    calibration=calibration,
                    pick=None,
                    max_side=vision.DEFAULT_MAX_SIDE,
                )
            )
            movie = prefix.with_suffix(".mp4")
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-loglevel",
                    "error",
                    "-i",
                    str(movie),
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(folder / "annotated.mp4"),
                ],
                check=True,
            )
            movie.unlink()
    except ValueError as exc:
        return {"error": str(exc)}, 400
    except Exception:
        app.logger.exception("Vision processing failed")
        return {"error": "Processing failed. Check the terminal for details."}, 500
    return {"id": str(rid)}


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8001)
