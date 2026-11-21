"""Shared read-only filesystem safeguards for this starter toolkit."""
from pathlib import Path

MAX_FILE_BYTES = 1_000_000


def safe_workspace_file(workspace: str | Path, relative_path: str, extension: str) -> Path:
    """Resolve an existing, small file within one explicitly chosen workspace.

    The user-facing tools accept *relative paths only*. Resolving symlinks before
    the containment check also blocks a symlink escaping the workspace.
    This is a starter boundary, not an OS sandbox or a race-free security primitive.
    """
    base = Path(workspace).expanduser().resolve(strict=True)
    if not base.is_dir():
        raise ValueError("Configured workspace is not a directory")
    requested = Path(relative_path)
    if requested.is_absolute() or not relative_path.strip():
        raise ValueError("Provide a nonempty path relative to the workspace")
    if ".." in requested.parts:
        raise ValueError("Parent-directory traversal is not permitted")
    file_path = (base / requested).resolve(strict=True)
    if not file_path.is_relative_to(base):
        raise ValueError("Access outside the workspace is not permitted")
    if not file_path.is_file() or file_path.suffix.lower() != extension:
        raise ValueError(f"Expected an existing {extension} file")
    if file_path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("File is too large for this starter tool (1 MB limit)")
    return file_path
