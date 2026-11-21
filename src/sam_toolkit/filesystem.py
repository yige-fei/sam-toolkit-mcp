"""Shared read-only filesystem safeguards for this starter toolkit."""
from pathlib import Path
from .errors import SamToolkitError

MAX_FILE_BYTES = 1_000_000


def _resolve_existing(path: Path) -> Path | None:
    """Fully resolve an existing path, or return None if that is not possible.

    Covers missing paths and unreadable directories (OSError), symlink loops
    (RuntimeError on Python 3.11/3.12) and embedded NUL bytes (ValueError).
    The original exception is dropped because its message holds absolute paths.
    """
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None


def safe_workspace_file(workspace: str | Path, relative_path: str, extension: str) -> Path:
    """Resolve an existing, small file within one explicitly chosen workspace.

    The user-facing tools accept *relative paths only*. Resolving symlinks before
    the containment check also blocks a symlink escaping the workspace.
    This is a starter boundary, not an OS sandbox or a race-free security primitive.
    """
    # Path("") means the current directory; never treat a blank setting that way.
    if isinstance(workspace, str) and not workspace.strip():
        raise SamToolkitError("Configured workspace is empty; provide a directory path")
    base = _resolve_existing(Path(workspace).expanduser())
    if base is None or not base.is_dir():
        raise SamToolkitError("Configured workspace is not an accessible directory")
    requested = Path(relative_path)
    if requested.is_absolute() or not relative_path.strip():
        raise SamToolkitError("Provide a nonempty path relative to the workspace")
    if ".." in requested.parts:
        raise SamToolkitError("Parent-directory traversal is not permitted")
    file_path = _resolve_existing(base / requested)
    # One message for "missing" and "escapes via symlink", so callers cannot use
    # error text to learn whether a path outside the workspace exists.
    if file_path is None or not file_path.is_relative_to(base):
        raise SamToolkitError(f"File is missing or outside the workspace: {relative_path}")
    if not file_path.is_file() or file_path.suffix.lower() != extension:
        raise SamToolkitError(f"Expected an existing {extension} file")
    try:
        size = file_path.stat().st_size
    except OSError as exc:
        raise SamToolkitError(f"Cannot read file: {relative_path}") from exc
    if size > MAX_FILE_BYTES:
        raise SamToolkitError("File is too large for this starter tool (1 MB limit)")
    return file_path
