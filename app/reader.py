"""CSV bytes -> list of raw row dicts. Trust boundary: every bad file becomes ImportProblem."""
import csv
import io
import re

REQUIRED_COLUMNS = ["address", "city", "state", "list_price", "source"]


class ImportProblem(Exception):
    pass


def read_csv(data: bytes) -> list[dict]:
    if not data.strip():
        raise ImportProblem("File is empty.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        raise ImportProblem("File is not a CSV (binary content).")
    try:
        lines = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    except csv.Error as e:
        raise ImportProblem(f"File is not a readable CSV: {e}.") from e
    if not lines:
        raise ImportProblem("File is empty.")
    header = [h.strip().lower() for h in lines[0]]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ImportProblem(f"Missing required columns: {', '.join(missing)}.")
    if len(lines) == 1:
        raise ImportProblem("File has a header but no data rows.")
    return [dict(zip(header, r + [""] * (len(header) - len(r)))) for r in lines[1:]]
