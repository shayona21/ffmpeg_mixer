"""AD Mixer web app: upload original episode audio + AD audio, track progress, download the mix."""

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid

from flask import Flask, abort, jsonify, render_template, request, send_from_directory

import ad_inputs
import config
import mixer

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_GB * 1024 ** 3
os.makedirs(config.JOBS_DIR, exist_ok=True)

_job_slots = threading.Semaphore(config.MAX_CONCURRENT_JOBS)
_JOB_ID = re.compile(r"^[a-f0-9]{32}$")


# ---------------------------------------------------------------------------
# Job status lives on disk so any gunicorn worker can read it.
# ---------------------------------------------------------------------------
def _job_dir(job_id):
    if not _JOB_ID.match(job_id):
        abort(404)
    return os.path.join(config.JOBS_DIR, job_id)


def _read_status(job_id):
    path = os.path.join(_job_dir(job_id), "status.json")
    if not os.path.exists(path):
        abort(404)
    with open(path) as f:
        return json.load(f)


def _write_status(job_dir, status):
    tmp = os.path.join(job_dir, "status.json.tmp")
    with open(tmp, "w") as f:
        json.dump(status, f)
    os.replace(tmp, os.path.join(job_dir, "status.json"))


def _cleanup_old_jobs():
    cutoff = time.time() - config.JOB_TTL_HOURS * 3600
    for name in os.listdir(config.JOBS_DIR):
        path = os.path.join(config.JOBS_DIR, name)
        if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
            shutil.rmtree(path, ignore_errors=True)


def _safe_name(filename):
    stem = os.path.splitext(os.path.basename(filename))[0]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return stem or "episode"


def _run_job(job_dir, orig_path, ad_paths, basename):
    status = {"state": "queued", "stage": "Waiting for a free slot", "progress": 0,
              "log": [], "report": None, "error": None, "started": time.time()}
    _write_status(job_dir, status)

    def on_progress(stage, pct):
        status.update(state="running", stage=stage, progress=pct)
        _write_status(job_dir, status)

    def log(msg):
        status["log"].append(msg)
        _write_status(job_dir, status)

    with _job_slots:
        try:
            status["state"] = "running"
            report = mixer.run(job_dir, orig_path, ad_paths, basename, on_progress, log)
            status.update(state="done", stage="Done", progress=100, report=report)
        except mixer.MixError as e:
            status.update(state="error", error=str(e))
        except Exception as e:  # noqa: BLE001
            status.update(state="error", error=f"Unexpected error: {e}")
            status["log"].append(traceback.format_exc())
        finally:
            status["finished"] = time.time()
            _write_status(job_dir, status)
            # Uploaded inputs are no longer needed.
            shutil.rmtree(os.path.join(job_dir, "input"), ignore_errors=True)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html",
                           audio_ext=",".join(sorted(config.ALLOWED_AUDIO_EXT)))


@app.route("/api/jobs", methods=["POST"])
def create_job():
    original = request.files.get("original")
    ad_files = request.files.getlist("ad")
    if not original or not original.filename or not any(f and f.filename for f in ad_files):
        return jsonify(error="Please upload both the original episode audio and the AD audio "
                             "(the AD tool's ZIP or its audio files)."), 400

    o_ext = os.path.splitext(original.filename)[1].lower()
    if o_ext not in config.ALLOWED_AUDIO_EXT:
        return jsonify(error=f"Unsupported episode audio type '{o_ext}'."), 400

    _cleanup_old_jobs()
    job_id = uuid.uuid4().hex
    job_dir = os.path.join(config.JOBS_DIR, job_id)
    in_dir = os.path.join(job_dir, "input")
    os.makedirs(in_dir)
    try:
        ad_paths = ad_inputs.save_ad_uploads(ad_files, in_dir)
    except ad_inputs.AdInputError as e:
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify(error=str(e)), 400
    orig_path = os.path.join(in_dir, "episode" + o_ext)
    original.save(orig_path)

    basename = _safe_name(original.filename)
    _write_status(job_dir, {"state": "queued", "stage": "Queued", "progress": 0,
                            "log": [], "report": None, "error": None})
    threading.Thread(target=_run_job, args=(job_dir, orig_path, ad_paths, basename),
                     daemon=True).start()
    return jsonify(job_id=job_id)


@app.route("/api/jobs/<job_id>")
def job_status(job_id):
    return jsonify(_read_status(job_id))


@app.route("/api/jobs/<job_id>/download/<kind>")
def download(job_id, kind):
    status = _read_status(job_id)
    if status.get("state") != "done":
        abort(404)
    name = (status["report"]["files"] or {}).get(kind)
    if not name:
        abort(404)
    return send_from_directory(os.path.join(_job_dir(job_id), "output"), name,
                               as_attachment=True)


@app.route("/api/jobs/<job_id>/viewer")
def viewer(job_id):
    """Interactive level graph, shown inline on the results page."""
    status = _read_status(job_id)
    if status.get("state") != "done":
        abort(404)
    name = (status["report"]["files"] or {}).get("viewer")
    if not name:
        abort(404)
    return send_from_directory(os.path.join(_job_dir(job_id), "output"), name,
                               mimetype="text/html")


@app.errorhandler(413)
def too_large(_):
    return jsonify(error=f"Upload too large (limit {config.MAX_UPLOAD_GB} GB)."), 413


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=config.PORT, debug=False, threaded=True)
