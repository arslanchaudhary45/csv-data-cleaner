"""Unit tests for the CSV Data Cleaner service layer (csvcleaner.py).

Run from the project folder with:

    pip install -r requirements-dev.txt
    pytest

Tests use temporary data/cleaned directories, so they never touch
the real ``jobs.json`` or ``cleaned/``.
"""

from __future__ import annotations

import pytest

import csvcleaner


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Point the service at fresh temporary dirs per test."""
    monkeypatch.setattr(csvcleaner, "DATA_FILE", str(tmp_path / "jobs.json"))
    monkeypatch.setattr(csvcleaner, "CLEANED_DIR", str(tmp_path / "cleaned"))


GOOD = "name,age,city\nAlice,30,Karachi\nBob,25,Lahore\n"
MESSY = csvcleaner.SAMPLE_CSV


def test_parse_csv_happy_path():
    """A well-formed CSV parses into columns and row dicts."""
    columns, rows = csvcleaner.parse_csv(GOOD)
    assert columns == ["name", "age", "city"]
    assert rows[0] == {"name": "Alice", "age": "30", "city": "Karachi"}
    assert len(rows) == 2


def test_parse_csv_rejects_empty():
    """Empty input is refused."""
    with pytest.raises(csvcleaner.CleanerError, match="empty"):
        csvcleaner.parse_csv("   \n")


def test_parse_csv_rejects_duplicate_headers():
    """Duplicate column names are refused."""
    with pytest.raises(csvcleaner.CleanerError, match="duplicate column"):
        csvcleaner.parse_csv("a,a\n1,2\n")


def test_detect_type():
    """Cells classify as integer, number, date or text."""
    assert csvcleaner.detect_type("42") == "integer"
    assert csvcleaner.detect_type("3.5") == "number"
    assert csvcleaner.detect_type("2026-11-27") == "date"
    assert csvcleaner.detect_type("hello") == "text"


def test_analyze_csv_sample():
    """The sample has duplicates, missing values and inconsistent types."""
    analysis = csvcleaner.analyze_csv(MESSY)
    assert analysis["total_rows"] == 7
    assert analysis["duplicate_rows"] == 1
    assert analysis["empty_rows"] == 1
    missing = {m["column"]: m["missing"] for m in analysis["missing"]}
    assert missing["age"] == 2
    assert "age" in analysis["inconsistent_columns"]
    assert "score" in analysis["inconsistent_columns"]
    assert analysis["whitespace_cells"] >= 1


def test_analyze_csv_clean_file():
    """A clean file reports no issues."""
    analysis = csvcleaner.analyze_csv(GOOD)
    assert analysis["duplicate_rows"] == 0
    assert analysis["empty_rows"] == 0
    assert analysis["inconsistent_columns"] == []
    assert all(m["missing"] == 0 for m in analysis["missing"])


def test_clean_csv_removes_duplicates_and_empty():
    """Cleaning drops duplicates and empty rows, trims cells."""
    cleaned, report = csvcleaner.clean_csv(MESSY)
    assert report["duplicates_removed"] == 1
    assert report["empty_rows_removed"] == 1
    assert report["cells_trimmed"] >= 1
    assert report["rows_out"] == 5
    assert "Alice,30,Karachi,88" in cleaned
    assert "  Carol " not in cleaned


def test_clean_csv_fill_missing():
    """fill_missing fills every empty cell with the given value."""
    cleaned, report = csvcleaner.clean_csv(GOOD.replace("Bob,25,Lahore", "Bob,,Lahore"))
    assert report["cells_filled"] == 0  # no fill requested
    cleaned, report = csvcleaner.clean_csv(GOOD.replace("Bob,25,Lahore", "Bob,,Lahore"),
                                           fill_missing="unknown")
    assert report["cells_filled"] == 1
    assert "Bob,unknown,Lahore" in cleaned


def test_clean_csv_keep_duplicates_option():
    """Disabling duplicate removal keeps the duplicate rows."""
    _, report = csvcleaner.clean_csv(MESSY, drop_duplicates=False)
    assert report["duplicates_removed"] == 0
    assert report["rows_out"] == 6


def test_process_csv_saves_job_and_file(tmp_path):
    """Processing saves the job record and a cleaned CSV file."""
    job = csvcleaner.process_csv("messy.csv", MESSY)
    assert job["id"] == 1
    assert job["analysis"]["duplicate_rows"] == 1
    assert job["cleaning"]["rows_out"] == 5
    import os
    assert os.path.isfile(os.path.join(csvcleaner.CLEANED_DIR, "1.csv"))
    assert csvcleaner.get_job(1)["filename"] == "messy.csv"


def test_get_and_delete_job():
    """Getting a missing job fails; deleting removes job and file."""
    with pytest.raises(csvcleaner.CleanerError, match="No cleaning job"):
        csvcleaner.get_job(99)
    job = csvcleaner.process_csv("x.csv", GOOD)
    deleted = csvcleaner.delete_job(job["id"])
    assert deleted["id"] == job["id"]
    assert csvcleaner.load_jobs() == []


def test_load_jobs_corrupt_file(tmp_path, monkeypatch):
    """A corrupt jobs file falls back to an empty list."""
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    monkeypatch.setattr(csvcleaner, "DATA_FILE", str(bad))
    assert csvcleaner.load_jobs() == []


def test_rows_to_csv_round_trip():
    """Serializing parsed rows reproduces the CSV content."""
    columns, rows = csvcleaner.parse_csv(GOOD)
    text = csvcleaner.rows_to_csv(columns, rows)
    assert "Alice,30,Karachi" in text
    assert text.splitlines()[0] == "name,age,city"
