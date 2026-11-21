import tempfile
import unittest
from pathlib import Path
from sam_toolkit import inspect_python_file, summarize_csv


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


if __name__ == "__main__":
    unittest.main()
