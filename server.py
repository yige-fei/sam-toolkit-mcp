"""Thin MCP adapter around the standalone sam_toolkit library."""
import os
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from sam_toolkit import CsvSummary, PythonInspectionResult, SamToolkitError, inspect_python_file, summarize_csv

mcp = MCPServer("SamToolkit", instructions="Read-only Python and CSV inspection within an authorized workspace.")


def _workspace() -> str:
    workspace = os.getenv("SAM_TOOLKIT_WORKSPACE")
    if not workspace:
        raise ToolError("SAM_TOOLKIT_WORKSPACE is not set. Configure a trusted directory first.")
    return workspace


@mcp.tool()
def inspect_python(path: str) -> PythonInspectionResult:
    """Inspect top-level functions/classes in a Python file. Path must be relative to the authorized workspace."""
    try:
        return inspect_python_file(_workspace(), path)
    except SamToolkitError as exc:  # expected; message is client-safe
        raise ToolError(str(exc)) from exc


@mcp.tool()
def inspect_csv(path: str) -> CsvSummary:
    """Count rows, columns and missing cells in a UTF-8 CSV. Path must be relative to the authorized workspace."""
    try:
        return summarize_csv(_workspace(), path)
    except SamToolkitError as exc:  # expected; message is client-safe
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    mcp.run()  # local stdio; client starts and stops this process
