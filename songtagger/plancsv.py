"""Read and write plan CSVs so they survive a round trip through Excel or LibreOffice."""
import csv
import io
import re
import sys


class PlanError(ValueError):
    """The file isn't a song-tagger plan."""


# A UTF-8 byte-order mark tells Excel the file is UTF-8; without it Excel shows
# non-Latin titles and paths as garbage. Python's "utf-8-sig" writes it and also
# reads files with or without it.
ENCODING = "utf-8-sig"


def write_plan(path, cols, rows):
    with open(path, "w", newline="", encoding=ENCODING) as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_plan(path):
    """(columns, rows). Accepts UTF-8 with or without BOM, and the semicolon or tab
    separators Excel uses in some countries."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode(ENCODING)
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
        print(f"warning: {path} is not saved as UTF-8, so songs with non-Latin names may not\n"
              "be found. In Excel use 'Save As' > 'CSV UTF-8'.", file=sys.stderr)
    header = text.split("\n", 1)[0]
    delim = max(",;\t", key=header.count)
    rd = csv.DictReader(io.StringIO(text, newline=""), delimiter=delim)
    rows = list(rd)
    cols = rd.fieldnames or []
    if "file" not in cols or "action" not in cols:
        raise PlanError(f"{path} doesn't look like a song-tagger plan (no 'file'/'action' columns)")
    return cols, rows


def approved(row):
    return (row.get("action") or "").strip().lower() in ("auto", "yes")


# Spreadsheets "helpfully" turn "4/12" into a date and "2005" into 2005.0.
_VALID = {
    "tracknumber": re.compile(r"^\d{1,3}(/\d{1,3})?$"),
    "date": re.compile(r"^\d{4}(-\d\d(-\d\d)?)?$"),
}


def fix_spreadsheet_value(field, value):
    """The value to write, or None if a spreadsheet mangled it beyond repair."""
    value = value.strip()
    if field == "date" and re.fullmatch(r"\d{4}\.0", value):
        value = value[:4]
    rx = _VALID.get(field)
    return value if rx is None or rx.match(value) else None
