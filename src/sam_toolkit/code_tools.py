"""Static Python code inspection using the standard library AST."""
import ast
from pathlib import Path
from .filesystem import safe_workspace_file


def inspect_python_file(workspace: str | Path, relative_path: str) -> dict:
    """Describe functions and classes without executing the inspected file."""
    path = safe_workspace_file(workspace, relative_path, ".py")
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=relative_path)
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
