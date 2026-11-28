#!/usr/bin/env python3
"""CSV Data Cleaner — detect duplicates, missing values, and
inconsistent CSV data, then clean it.

Architecture
------------
This module is the **service layer**: pure functions that own the
analysis and cleaning (``analyze_csv``, ``clean_csv``,
``detect_type``) plus the store of cleaning jobs (``load_jobs`` /
``save_jobs``, ``save_job``, ``delete_job``). They raise
:class:`CleanerError` on bad input instead of printing or exiting,
so the command-line app and the Flask web app (``app.py``) can both
use them.

The ``cmd_*`` functions at the bottom are the thin command-line
wrappers. ``app.py`` does the same for HTTP requests.

Cleaned files are written to ``cleaned/`` next to this file; job
records (analysis summary + cleaning report) live in ``jobs.json``.
Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "jobs.json")
CLEANED_DIR = os.path.join(BASE_DIR, "cleaned")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CleanerError(ValueError):
    """Raised when a CSV cannot be analyzed or cleaned (bad input, missing job)."""


# ---------------------------------------------------------------------------
# Persistence (cleaning jobs)
# ---------------------------------------------------------------------------

def load_jobs() -> list[dict]:
    """Load saved cleaning jobs (empty list when missing/corrupt)."""
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        print(f"Warning: {DATA_FILE} is corrupted; starting with an "
              "empty list.", file=sys.stderr)
        return []
    return data if isinstance(data, list) else []


def save_jobs(jobs: list[dict]) -> None:
    """Persist ``jobs`` as indented JSON."""
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=2, ensure_ascii=False)


def next_id(jobs: list[dict]) -> int:
    """Return the next free job id for ``jobs``."""
    return max((j["id"] for j in jobs), default=0) + 1


def find_job(jobs: list[dict], job_id: int) -> dict | None:
    """Return the job with ``job_id``, or ``None`` when missing."""
    for job in jobs:
        if job["id"] == job_id:
            return job
    return None


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def parse_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """Parse CSV text into ``(columns, rows)``.

    Raises :class:`CleanerError` on empty input or a headerless file.
    The first row is the header; rows shorter than the header are
    padded with empty strings, longer ones truncated.
    """
    if not text.strip():
        raise CleanerError("The CSV is empty.")
    reader = csv.reader(io.StringIO(text))
    try:
        rows = list(reader)
    except csv.Error as exc:
        raise CleanerError(f"Could not parse the CSV: {exc}")
    if not rows or not any(cell.strip() for cell in rows[0]):
        raise CleanerError("The CSV has no header row.")
    columns = [c.strip() for c in rows[0]]
    if len(set(columns)) != len(columns):
        raise CleanerError("The CSV header has duplicate column names.")
    parsed: list[dict[str, str]] = []
    for raw in rows[1:]:
        if not any(cell.strip() for cell in raw):
            parsed.append({c: "" for c in columns})
            continue
        padded = (list(raw) + [""] * len(columns))[:len(columns)]
        parsed.append(dict(zip(columns, padded)))
    return columns, parsed


def detect_type(value: str) -> str:
    """Classify one non-empty cell as ``integer`` / ``number`` / ``date`` / ``text``."""
    value = value.strip()
    try:
        int(value)
        return "integer"
    except ValueError:
        pass
    try:
        float(value)
        return "number"
    except ValueError:
        pass
    if DATE_RE.match(value):
        return "date"
    return "text"


def rows_to_csv(columns: list[str], rows: list[dict[str, str]]) -> str:
    """Serialize ``rows`` back to CSV text with the given header."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({c: row.get(c, "") for c in columns})
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Service operations
# ---------------------------------------------------------------------------

def analyze_csv(text: str) -> dict:
    """Analyze CSV text and return the full report.

    The report covers row/column counts, exact duplicate rows,
    missing values per column, inconsistent value types per column,
    cells with leading/trailing whitespace, and fully empty rows.
    """
    columns, rows = parse_csv(text)
    seen: dict[tuple, int] = {}
    duplicate_rows = 0
    for row in rows:
        key = tuple(row.get(c, "") for c in columns)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            duplicate_rows += 1
    missing: list[dict] = []
    types: list[dict] = []
    whitespace_cells = 0
    for col in columns:
        values = [r.get(col, "") for r in rows]
        non_empty = [v for v in values if v.strip() != ""]
        missing.append({"column": col, "missing": len(values) - len(non_empty),
                        "percent": round(100 * (len(values) - len(non_empty)) / len(values), 1)
                        if values else 0.0})
        found = sorted({detect_type(v) for v in non_empty})
        types.append({"column": col, "types": found,
                      "consistent": len(found) <= 1})
        whitespace_cells += sum(1 for v in values if v != v.strip() and v.strip())
    empty_rows = sum(1 for r in rows if all(not r.get(c, "").strip() for c in columns))
    return {
        "columns": columns,
        "total_rows": len(rows),
        "duplicate_rows": duplicate_rows,
        "duplicate_groups": sum(1 for c in seen.values() if c > 1),
        "missing": missing,
        "types": types,
        "whitespace_cells": whitespace_cells,
        "empty_rows": empty_rows,
        "inconsistent_columns": [t["column"] for t in types if not t["consistent"]],
    }


def clean_csv(text: str, drop_duplicates: bool = True, drop_empty_rows: bool = True,
              trim_whitespace: bool = True,
              fill_missing: str | None = None) -> tuple[str, dict]:
    """Clean CSV text; return ``(cleaned_csv, report)``.

    The report counts rows removed as duplicates/empty, cells trimmed
    and cells filled. ``fill_missing`` fills every empty cell with
    that value (``None`` leaves them empty).
    """
    columns, rows = parse_csv(text)
    report = {"rows_in": len(rows), "duplicates_removed": 0,
              "empty_rows_removed": 0, "cells_trimmed": 0,
              "cells_filled": 0, "rows_out": 0}
    out: list[dict[str, str]] = []
    seen: set[tuple] = set()
    for row in rows:
        if drop_empty_rows and all(not row.get(c, "").strip() for c in columns):
            report["empty_rows_removed"] += 1
            continue
        cleaned = dict(row)
        if trim_whitespace:
            for col in columns:
                if cleaned.get(col, "") != cleaned.get(col, "").strip():
                    report["cells_trimmed"] += 1
                    cleaned[col] = cleaned[col].strip()
        if drop_duplicates:
            key = tuple(cleaned.get(c, "") for c in columns)
            if key in seen:
                report["duplicates_removed"] += 1
                continue
            seen.add(key)
        if fill_missing is not None:
            for col in columns:
                if cleaned.get(col, "") == "":
                    cleaned[col] = fill_missing
                    report["cells_filled"] += 1
        out.append(cleaned)
    report["rows_out"] = len(out)
    return rows_to_csv(columns, out), report


def process_csv(filename: str, text: str, drop_duplicates: bool = True,
                drop_empty_rows: bool = True, trim_whitespace: bool = True,
                fill_missing: str | None = None) -> dict:
    """Analyze and clean an uploaded CSV; save the job and cleaned file.

    Returns the job record (analysis + cleaning report). Raises
    :class:`CleanerError` on bad CSV input.
    """
    analysis = analyze_csv(text)
    cleaned, report = clean_csv(text, drop_duplicates, drop_empty_rows,
                                trim_whitespace, fill_missing)
    jobs = load_jobs()
    job = {
        "id": next_id(jobs),
        "filename": filename,
        "created": datetime.now().isoformat(timespec="seconds"),
        "analysis": analysis,
        "cleaning": report,
        "options": {"drop_duplicates": drop_duplicates,
                    "drop_empty_rows": drop_empty_rows,
                    "trim_whitespace": trim_whitespace,
                    "fill_missing": fill_missing},
    }
    os.makedirs(CLEANED_DIR, exist_ok=True)
    with open(os.path.join(CLEANED_DIR, f"{job['id']}.csv"), "w",
              encoding="utf-8", newline="") as f:
        f.write(cleaned)
    jobs.insert(0, job)
    save_jobs(jobs)
    return job


def get_job(job_id: int) -> dict:
    """Return a saved job; raise :class:`CleanerError` when missing."""
    job = find_job(load_jobs(), job_id)
    if job is None:
        raise CleanerError(f"No cleaning job with id {job_id}.")
    return job


def delete_job(job_id: int) -> dict:
    """Delete a job and its cleaned file; return the job."""
    jobs = load_jobs()
    job = find_job(jobs, job_id)
    if job is None:
        raise CleanerError(f"No cleaning job with id {job_id}.")
    jobs.remove(job)
    save_jobs(jobs)
    path = os.path.join(CLEANED_DIR, f"{job_id}.csv")
    if os.path.exists(path):
        os.unlink(path)
    return job


def format_analysis(analysis: dict) -> str:
    """Render an analysis report as plain text for the command line."""
    lines = [
        f"Rows: {analysis['total_rows']}  |  Columns: {len(analysis['columns'])}",
        f"Duplicate rows: {analysis['duplicate_rows']} "
        f"({analysis['duplicate_groups']} groups)",
        f"Empty rows: {analysis['empty_rows']}  |  "
        f"Cells with extra whitespace: {analysis['whitespace_cells']}",
        "",
        "Missing values per column:",
    ]
    for m in analysis["missing"]:
        lines.append(f"  {m['column']:<20} {m['missing']:>4} missing ({m['percent']}%)")
    lines.append("")
    lines.append("Value types per column:")
    for t in analysis["types"]:
        flag = "" if t["consistent"] else "  <-- INCONSISTENT"
        lines.append(f"  {t['column']:<20} {', '.join(t['types'])}{flag}")
    return "\n".join(lines)


SAMPLE_CSV = """name,age,city,score
Alice,30,Karachi,88
Bob,,Lahore,92
Alice,30,Karachi,88
  Carol ,25,Islamabad,abc
Dave,not-a-number,Rawalpindi,75
,,,
Eve,28,Karachi,91
"""


# ---------------------------------------------------------------------------
# Command-line wrappers (thin: arguments -> service -> printed output)
# ---------------------------------------------------------------------------

def _read_input(path: str | None) -> str:
    """Read CSV text from ``path`` (or stdin when ``None``)."""
    if path is None:
        return sys.stdin.read()
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError as exc:
        raise CleanerError(f"Could not read {path!r}: {exc}")


def cmd_analyze(args: argparse.Namespace) -> int:
    """Analyze a CSV from parsed CLI arguments."""
    try:
        text = _read_input(args.file)
        print(format_analysis(analyze_csv(text)))
    except CleanerError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    """Clean a CSV from parsed CLI arguments."""
    try:
        text = _read_input(args.file)
        cleaned, report = clean_csv(text, args.drop_duplicates,
                                    args.drop_empty_rows, args.trim,
                                    args.fill_missing)
    except CleanerError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            f.write(cleaned)
        print(f"Wrote cleaned CSV to {args.out}.")
    else:
        print(cleaned, end="")
    print(f"Rows: {report['rows_in']} → {report['rows_out']} "
          f"(duplicates removed: {report['duplicates_removed']}, "
          f"empty rows removed: {report['empty_rows_removed']}, "
          f"cells trimmed: {report['cells_trimmed']}, "
          f"cells filled: {report['cells_filled']}).", file=sys.stderr)
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    """Analyze the built-in messy sample from parsed CLI arguments."""
    print(format_analysis(analyze_csv(SAMPLE_CSV)))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """List saved cleaning jobs from parsed CLI arguments."""
    jobs = load_jobs()
    if not jobs:
        print("No cleaning jobs yet.")
        return 0
    for job in jobs:
        a = job["analysis"]
        print(f"[{job['id']}] {job['filename']} — {a['total_rows']} rows, "
              f"{a['duplicate_rows']} duplicates, "
              f"{job['cleaning']['rows_out']} rows after cleaning, "
              f"{job['created']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="csvcleaner.py",
        description="CSV Data Cleaner — detect duplicates, missing values "
                    "and inconsistent CSV data, then clean it.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("analyze", help="Analyze a CSV file (or stdin).")
    p.add_argument("file", nargs="?", help="CSV file (default: stdin).")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("clean", help="Clean a CSV file (or stdin).")
    p.add_argument("file", nargs="?", help="CSV file (default: stdin).")
    p.add_argument("--out", help="Write the cleaned CSV to this file.")
    p.add_argument("--no-drop-duplicates", dest="drop_duplicates",
                   action="store_false", help="Keep duplicate rows.")
    p.add_argument("--no-drop-empty", dest="drop_empty_rows",
                   action="store_false", help="Keep fully empty rows.")
    p.add_argument("--no-trim", dest="trim", action="store_false",
                   help="Do not trim whitespace from cells.")
    p.add_argument("--fill-missing", default=None,
                   help="Fill empty cells with this value.")
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser("sample", help="Analyze the built-in messy sample CSV.")
    p.set_defaults(func=cmd_sample)

    p = sub.add_parser("list", help="List saved cleaning jobs.")
    p.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for the command-line app."""
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
