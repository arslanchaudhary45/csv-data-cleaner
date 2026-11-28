# CSV Data Cleaner

Detect duplicates, missing values, and inconsistent CSV data — then
clean it. Upload a CSV file or paste CSV text; the cleaner reports
exact duplicate rows, missing values per column, inconsistent value
types per column (integer / number / date / text), cells with extra
whitespace and fully empty rows, and writes a cleaned CSV you can
download.

## Setup

```bash
cd csv-data-cleaner
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Web app

```bash
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000 in your browser. The web app covers
everything the CLI does: upload or paste a CSV, choose cleaning
options (drop duplicates, drop empty rows, trim whitespace, fill
missing values), view the analysis, download the cleaned CSV, and
keep a cleaning history — plus a one-click messy sample. Set the
`PORT` environment variable to run on a different port.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests in `tests/` cover the service layer in `csvcleaner.py`:
parsing, type detection, duplicate/missing/inconsistent detection,
cleaning options, fill-missing, job storage and corrupt data files.

## Architecture

- `csvcleaner.py` — the service layer: CSV parsing, analysis,
  cleaning and job storage (typed functions, `CleanerError` on bad
  input). The `cmd_*` functions at the bottom are thin command-line
  wrappers.
- `app.py` — the Flask web UI: thin routes that validate HTTP input
  and call the service. No cleaning rules live in the routes.
- `templates/` + `static/` — the web pages and the shared design
  system (same layout, colors and components as the other projects).
- `jobs.json` — cleaning job records (created on first use).
- `cleaned/` — the cleaned CSV files, one per job.

## Command line

```bash
cd csv-data-cleaner
python3 csvcleaner.py --help
```

## Commands

### Analyze a CSV

```bash
python3 csvcleaner.py analyze data.csv
cat data.csv | python3 csvcleaner.py analyze
```

### Clean a CSV

```bash
python3 csvcleaner.py clean data.csv --out data-cleaned.csv
python3 csvcleaner.py clean data.csv --fill-missing unknown --out out.csv
python3 csvcleaner.py clean data.csv --no-drop-duplicates --no-trim
```

### Analyze the built-in messy sample

```bash
python3 csvcleaner.py sample
```

### List saved cleaning jobs

```bash
python3 csvcleaner.py list
```

## Data

Cleaning jobs are saved in `jobs.json`; cleaned files are saved in
`cleaned/<job-id>.csv` in this folder.
