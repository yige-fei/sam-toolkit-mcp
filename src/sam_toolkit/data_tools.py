"""Simple, dependency-free CSV inspection (no arbitrary code execution)."""
import csv
from pathlib import Path
from typing import TypedDict
from .errors import SamToolkitError
from .filesystem import safe_workspace_file


class CsvSummary(TypedDict):
    file: str
    rows: int
    columns: list[str]
    missing_values: dict[str, int]


def summarize_csv(workspace: str | Path, relative_path: str) -> CsvSummary:
    """Count data rows and missing (empty) cells in a small UTF-8 CSV."""
    path = safe_workspace_file(workspace, relative_path, ".csv")
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames
            if not columns or any(not name for name in columns) or len(set(columns)) != len(columns):
                raise SamToolkitError("CSV needs nonempty, unique column headers")
            missing = {col: 0 for col in columns}
            count = 0
            for record in reader:
                if None in record or any(value is None for value in record.values()):
                    raise SamToolkitError("CSV row has a different number of fields from the header")
                count += 1
                for col, value in record.items():
                    if not value.strip():
                        missing[col] += 1
    except UnicodeDecodeError as exc:
        raise SamToolkitError(f"File is not valid UTF-8 text: {relative_path}") from exc
    except csv.Error as exc:  # e.g. oversized field, bad quoting
        raise SamToolkitError(f"Malformed CSV in {relative_path}: {exc}") from exc
    except OSError as exc:
        raise SamToolkitError(f"Cannot read file: {relative_path}") from exc
    return {"file": relative_path, "rows": count, "columns": columns, "missing_values": missing}
