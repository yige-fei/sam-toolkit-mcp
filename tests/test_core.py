import contextlib
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import get_type_hints
from sam_toolkit import (
    CsvSummary,
    PythonClassInfo,
    PythonFunctionInfo,
    PythonInspectionResult,
    SamToolkitError,
    inspect_python_file,
    summarize_csv,
)

ROOT = Path(__file__).resolve().parents[1]


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "sample.py").write_text("def hello():\n    return 'hi'\n\nclass A:\n    def run(self):\n        pass\n", encoding="utf-8")
        (self.root / "numbers.csv").write_text("a,b\n1,\n2,3\n", encoding="utf-8")

    def test_python_ast(self):
        result = inspect_python_file(self.root, "sample.py")
        self.assertEqual(result["functions"][0]["name"], "hello")
        self.assertEqual(result["classes"][0]["methods"], ["run"])

    def test_csv(self):
        result = summarize_csv(self.root, "numbers.csv")
        self.assertEqual(result["rows"], 2)
        self.assertEqual(result["missing_values"], {"a": 0, "b": 1})

    def test_traversal_blocked(self):
        with self.assertRaises(ValueError):
            inspect_python_file(self.root, "../somewhere.py")

    def test_absolute_blocked(self):
        with self.assertRaises(ValueError):
            inspect_python_file(self.root, str(self.root / "sample.py"))

    def test_symlink_escape_blocked(self):
        with tempfile.TemporaryDirectory() as external:
            target = Path(external) / "private.py"
            target.write_text("x=1\n", encoding="utf-8")
            link = self.root / "linked.py"
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                inspect_python_file(self.root, "linked.py")

    def test_malformed_csv(self):
        (self.root / "bad.csv").write_text("x,y\n1,2,3\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            summarize_csv(self.root, "bad.csv")

    def test_duplicate_headers(self):
        (self.root / "bad.csv").write_text("x,x\n1,2\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            summarize_csv(self.root, "bad.csv")

    def test_size_limit(self):
        (self.root / "big.py").write_text("#" * 1_000_001, encoding="utf-8")
        with self.assertRaises(ValueError):
            inspect_python_file(self.root, "big.py")


class ErrorContractTests(unittest.TestCase):
    """Expected failures raise SamToolkitError with messages free of absolute paths."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.outside = Path(outside.name)
        (self.outside / "private.py").write_text("SECRET = 1\n", encoding="utf-8")
        (self.root / "sample.py").write_text("def hello():\n    return 'hi'\n\nclass A:\n    def run(self):\n        pass\n", encoding="utf-8")
        (self.root / "numbers.csv").write_text("a,b\n1,\n2,3\n", encoding="utf-8")

    def assert_safe_error(self, func, relative_path, workspace=None):
        """Call func, require SamToolkitError, and check no absolute path leaks."""
        with self.assertRaises(SamToolkitError) as ctx:
            func(self.root if workspace is None else workspace, relative_path)
        message = str(ctx.exception)
        forbidden = {str(self.root), str(self.root.resolve()), str(self.outside), str(self.outside.resolve())}
        if workspace is not None and str(workspace).strip():
            forbidden.add(str(workspace))
        for path in forbidden:
            self.assertNotIn(path, message)
        self.assertNotIn("[Errno", message)
        return message

    def test_error_type_is_backward_compatible(self):
        self.assertTrue(issubclass(SamToolkitError, ValueError))

    def test_successful_results_keep_their_structure(self):
        self.assertEqual(inspect_python_file(self.root, "sample.py"), {
            "file": "sample.py",
            "functions": [{"name": "hello", "line": 1, "async": False}],
            "classes": [{"name": "A", "line": 4, "methods": ["run"]}],
        })
        self.assertEqual(summarize_csv(self.root, "numbers.csv"), {
            "file": "numbers.csv", "rows": 2, "columns": ["a", "b"], "missing_values": {"a": 0, "b": 1},
        })

    def test_missing_file(self):
        message = self.assert_safe_error(inspect_python_file, "nope.py")
        self.assertIn("nope.py", message)
        self.assert_safe_error(summarize_csv, "nope.csv")

    def test_invalid_workspace(self):
        self.assert_safe_error(inspect_python_file, "sample.py", workspace=self.root / "does-not-exist")
        self.assert_safe_error(inspect_python_file, "sample.py", workspace=self.root / "sample.py")

    def test_blank_workspace_is_not_the_current_directory(self):
        (self.root / "   ").mkdir()  # a blank-looking name must not be picked up either
        with contextlib.chdir(self.root):  # cwd contains sample.py, which must not be read
            for blank in ("", "   "):
                message = self.assert_safe_error(inspect_python_file, "sample.py", workspace=blank)
                self.assertIn("workspace is empty", message)
            # An explicit "." is still a deliberate, legitimate choice.
            self.assertEqual(inspect_python_file(".", "sample.py")["functions"][0]["name"], "hello")

    def test_absolute_path(self):
        self.assert_safe_error(inspect_python_file, str(self.root / "sample.py"))

    def test_parent_traversal(self):
        (self.root / "sub").mkdir()
        message = self.assert_safe_error(inspect_python_file, "sub/../sample.py")
        self.assertIn("traversal", message)

    def test_symlink_escape_existing_and_missing_targets_are_indistinguishable(self):
        link = self.root / "escape.py"
        link.symlink_to(self.outside / "private.py")
        existing_message = self.assert_safe_error(inspect_python_file, "escape.py")
        link.unlink()
        link.symlink_to(self.outside / "ghost.py")
        missing_message = self.assert_safe_error(inspect_python_file, "escape.py")
        self.assertEqual(existing_message, missing_message)

    def test_directory_symlink_escape_is_indistinguishable(self):
        (self.root / "out").symlink_to(self.outside, target_is_directory=True)
        (self.root / "in").mkdir()
        messages = {
            self.assert_safe_error(inspect_python_file, "out/private.py").replace("out/private.py", "<p>"),
            self.assert_safe_error(inspect_python_file, "out/ghost.py").replace("out/ghost.py", "<p>"),
            self.assert_safe_error(inspect_python_file, "in/ghost.py").replace("in/ghost.py", "<p>"),
        }
        self.assertEqual(len(messages), 1, messages)

    def test_symlink_loop(self):
        (self.root / "loop.py").symlink_to(self.root / "loop.py")
        self.assert_safe_error(inspect_python_file, "loop.py")

    def test_syntax_error(self):
        (self.root / "broken.py").write_text("x = 1\ndef f(:\n", encoding="utf-8")
        message = self.assert_safe_error(inspect_python_file, "broken.py")
        self.assertIn("line 2", message)

    def test_invalid_utf8_python(self):
        (self.root / "latin.py").write_bytes(b"s = '\xe9'\n")
        self.assert_safe_error(inspect_python_file, "latin.py")

    def test_deeply_nested_python(self):
        (self.root / "deep.py").write_text("x = " + "-" * 200_000 + "1\n", encoding="utf-8")
        self.assert_safe_error(inspect_python_file, "deep.py")

    def test_malformed_csv(self):
        (self.root / "bad.csv").write_text("x,y\n1,2,3\n", encoding="utf-8")
        self.assert_safe_error(summarize_csv, "bad.csv")

    def test_oversized_csv_field(self):
        (self.root / "wide.csv").write_text("h\n" + "x" * 200_000 + "\n", encoding="utf-8")
        message = self.assert_safe_error(summarize_csv, "wide.csv")
        self.assertIn("Malformed CSV", message)

    def test_invalid_utf8_csv(self):
        (self.root / "latin.csv").write_bytes(b"a\n\xe9\n")
        self.assert_safe_error(summarize_csv, "latin.csv")


class ResultTypeTests(unittest.TestCase):
    """The declared TypedDicts describe exactly the keys the functions return."""

    def test_annotations_match_actual_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "s.py").write_text("async def a():\n    pass\n\nclass C:\n    def m(self):\n        pass\n", encoding="utf-8")
            (root / "d.csv").write_text("x\n1\n", encoding="utf-8")
            py = inspect_python_file(root, "s.py")
            data = summarize_csv(root, "d.csv")
        self.assertIs(get_type_hints(inspect_python_file)["return"], PythonInspectionResult)
        self.assertIs(get_type_hints(summarize_csv)["return"], CsvSummary)
        self.assertEqual(set(py), PythonInspectionResult.__required_keys__)
        self.assertEqual(set(py["functions"][0]), PythonFunctionInfo.__required_keys__)
        self.assertEqual(set(py["classes"][0]), PythonClassInfo.__required_keys__)
        self.assertEqual(set(data), CsvSummary.__required_keys__)


class PackagingTests(unittest.TestCase):
    def test_library_imports_without_mcp_or_pydantic(self):
        code = (
            "import sys, sam_toolkit; "
            "print(sorted({m.split('.')[0] for m in sys.modules} & {'mcp', 'pydantic', 'pydantic_core', 'typing_extensions'}))"
        )
        output = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip(), "[]")

    def test_no_new_dependencies(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["dependencies"], ["mcp>=2.0,<3.0"])

    def test_declares_python_312_minimum(self):
        # pydantic only builds schemas from stdlib typing.TypedDict on Python 3.12+.
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["requires-python"], ">=3.12")


if __name__ == "__main__":
    unittest.main()
