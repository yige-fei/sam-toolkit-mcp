"""Static Python code inspection using the standard library AST."""
import ast
from pathlib import Path
from typing import TypedDict
from .errors import SamToolkitError
from .filesystem import safe_workspace_file

# Functional syntax because "async" is a Python keyword and cannot be a class-body field.
PythonFunctionInfo = TypedDict("PythonFunctionInfo", {"name": str, "line": int, "async": bool})


class PythonClassInfo(TypedDict):
    name: str
    line: int
    methods: list[str]


class PythonInspectionResult(TypedDict):
    file: str
    functions: list[PythonFunctionInfo]
    classes: list[PythonClassInfo]


def inspect_python_file(workspace: str | Path, relative_path: str) -> PythonInspectionResult:
    """Describe functions and classes without executing the inspected file."""
    path = safe_workspace_file(workspace, relative_path, ".py")
    try:
        source = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SamToolkitError(f"File is not valid UTF-8 text: {relative_path}") from exc
    except OSError as exc:
        raise SamToolkitError(f"Cannot read file: {relative_path}") from exc
    try:
        tree = ast.parse(source, filename=relative_path)
    except SyntaxError as exc:
        where = f" at line {exc.lineno}" if exc.lineno else ""
        raise SamToolkitError(f"Python syntax error in {relative_path}{where}: {exc.msg}") from exc
    except ValueError as exc:  # Python 3.11 reports NUL bytes in source as ValueError
        raise SamToolkitError(f"Not valid Python source: {relative_path}") from exc
    except (MemoryError, RecursionError) as exc:  # CPython parser nesting limits
        raise SamToolkitError(f"Python source is too deeply nested to parse: {relative_path}") from exc
    functions = []
    classes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append({"name": node.name, "line": node.lineno, "async": isinstance(node, ast.AsyncFunctionDef)})
        elif isinstance(node, ast.ClassDef):
            classes.append({
                "name": node.name,
                "line": node.lineno,
                "methods": [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))],
            })
    return {"file": relative_path, "functions": functions, "classes": classes}
