#!/usr/bin/env python3
"""CSV Data Cleaner — web UI (Flask).

Thin routes only: each handler parses and validates its HTTP input,
calls one service function from :mod:`csvcleaner`, then renders a page
or redirects. All analysis and cleaning rules live in
``csvcleaner.py``.

Run it with:

    pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5000 in your browser.
Set the PORT environment variable to use a different port.
The command-line app still works: python3 csvcleaner.py --help
"""

from __future__ import annotations

import os
import sys

from flask import Flask, flash, redirect, render_template, request, send_from_directory, url_for

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import csvcleaner

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-key")

APP_NAME = "CSV Data Cleaner"
APP_TAGLINE = "Duplicates, missing values and inconsistent data — found and fixed"


@app.context_processor
def inject_globals() -> dict:
    """Make the app name and tagline available to every template."""
    return {"app_name": APP_NAME, "app_tagline": APP_TAGLINE}


@app.route("/")
def index() -> str:
    """Dashboard: upload form, sample button and job history."""
    return render_template("index.html", jobs=csvcleaner.load_jobs(), job=None)


@app.route("/clean", methods=["POST"])
def clean() -> str:
    """Upload a CSV (or paste one), analyze and clean it."""
    text = ""
    filename = "pasted.csv"
    uploaded = request.files.get("file")
    if uploaded is not None and uploaded.filename:
        filename = uploaded.filename
        try:
            text = uploaded.read().decode("utf-8")
        except UnicodeDecodeError:
            flash("The file is not a UTF-8 CSV.", "error")
            return redirect(url_for("index"))
    else:
        text = request.form.get("csv_text", "")
    if not text.strip():
        flash("Upload a CSV file or paste CSV text.", "error")
        return redirect(url_for("index"))
    fill_missing = (request.form.get("fill_missing") or "").strip() or None
    try:
        job = csvcleaner.process_csv(
            filename, text,
            drop_duplicates=bool(request.form.get("drop_duplicates")),
            drop_empty_rows=bool(request.form.get("drop_empty_rows")),
            trim_whitespace=bool(request.form.get("trim_whitespace")),
            fill_missing=fill_missing)
    except csvcleaner.CleanerError as exc:
        flash(str(exc), "error")
        return redirect(url_for("index"))
    flash(f"Cleaned {filename}: {job['cleaning']['rows_in']} → "
          f"{job['cleaning']['rows_out']} rows.", "success")
    return redirect(url_for("view", job_id=job["id"]))


@app.route("/sample", methods=["POST"])
def sample() -> str:
    """Analyze and clean the built-in messy sample CSV."""
    job = csvcleaner.process_csv("sample.csv", csvcleaner.SAMPLE_CSV)
    flash("Sample CSV cleaned.", "success")
    return redirect(url_for("view", job_id=job["id"]))


@app.route("/job/<int:job_id>")
def view(job_id: int) -> str:
    """Show one job's analysis and cleaning report."""
    try:
        job = csvcleaner.get_job(job_id)
    except csvcleaner.CleanerError as exc:
        flash(str(exc), "error")
        return redirect(url_for("index"))
    return render_template("index.html", jobs=csvcleaner.load_jobs(), job=job)


@app.route("/job/<int:job_id>/download")
def download(job_id: int):
    """Download a job's cleaned CSV."""
    try:
        csvcleaner.get_job(job_id)
    except csvcleaner.CleanerError as exc:
        flash(str(exc), "error")
        return redirect(url_for("index"))
    path = os.path.join(csvcleaner.CLEANED_DIR, f"{job_id}.csv")
    if not os.path.isfile(path):
        flash("Cleaned file is missing.", "error")
        return redirect(url_for("index"))
    return send_from_directory(csvcleaner.CLEANED_DIR, f"{job_id}.csv",
                               as_attachment=True,
                               download_name=f"cleaned-{job_id}.csv")


@app.route("/job/<int:job_id>/delete", methods=["POST"])
def delete(job_id: int) -> str:
    """Delete a cleaning job and its cleaned file."""
    try:
        job = csvcleaner.delete_job(job_id)
    except csvcleaner.CleanerError as exc:
        flash(str(exc), "error")
        return redirect(url_for("index"))
    flash(f"Deleted cleaning job [{job['id']}] {job['filename']!r}.", "success")
    return redirect(url_for("index"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port)
