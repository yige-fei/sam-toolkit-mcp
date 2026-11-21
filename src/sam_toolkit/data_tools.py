"""Simple, dependency-free CSV inspection (no arbitrary code execution)."""
import csv
from pathlib import Path
from .filesystem import safe_workspace_file


def summarize_csv(workspace: str | Path, relative_path: str) -> dict:
    """Count data rows and missing (empty) cells in a small UTF-8 CSV."""
    path = safe_workspace_file(workspace, relative_path, ".csv")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames
        if not columns or any(not name for name in columns) or len(set(columns)) != len(columns):
            raise ValueError("CSV needs nonempty, unique column headers")
        missing = {col: 0 for col in columns}
        count = 0
        for record in reader:
            if None in record or any(value is None for value in record.values()):
                raise ValueError("CSV row has a different number of fields from the header")
            count += 1
            for col, value in record.items():
                if not value.strip():
                    missing[col] += 1
    return {"file": relative_path, "rows": count, "columns": columns, "missing_values": missing}
