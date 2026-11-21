"""MCP adapter tests: an in-process MCP client talks to the real server object."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make server.py importable
import server  # noqa: E402


class ServerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.outside = Path(outside.name)
        (self.outside / "private.py").write_text("SECRET = 1\n", encoding="utf-8")
        (self.root / "demo.py").write_text("def greet():\n    pass\n", encoding="utf-8")
        (self.root / "data.csv").write_text("a,b\n1,\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"SAM_TOOLKIT_WORKSPACE": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    async def call(self, tool, path):
        async with Client(server.mcp) as client:
            return await client.call_tool(tool, {"path": path})

    def assert_safe_text(self, result):
        self.assertTrue(result.is_error)
        text = result.content[0].text
        for path in {str(self.root), str(self.root.resolve()), str(self.outside), str(self.outside.resolve())}:
            self.assertNotIn(path, text)
        self.assertNotIn("[Errno", text)
        return text

    async def test_tools_and_inputs_unchanged(self):
        async with Client(server.mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        self.assertEqual(set(tools), {"inspect_python", "inspect_csv"})
        for tool in tools.values():
            self.assertEqual(tool.input_schema["required"], ["path"])
            self.assertEqual(set(tool.input_schema["properties"]), {"path"})

    async def test_successful_results_keep_their_structure(self):
        py = await self.call("inspect_python", "demo.py")
        self.assertFalse(py.is_error)
        self.assertEqual(py.structured_content, {
            "file": "demo.py", "functions": [{"name": "greet", "line": 1, "async": False}], "classes": [],
        })
        data = await self.call("inspect_csv", "data.csv")
        self.assertFalse(data.is_error)
        self.assertEqual(data.structured_content, {
            "file": "data.csv", "rows": 1, "columns": ["a", "b"], "missing_values": {"a": 0, "b": 1},
        })

    async def test_missing_file(self):
        text = self.assert_safe_text(await self.call("inspect_python", "nope.py"))
        self.assertIn("nope.py", text)

    async def test_absolute_path(self):
        self.assert_safe_text(await self.call("inspect_python", str(self.root / "demo.py")))

    async def test_parent_traversal(self):
        text = self.assert_safe_text(await self.call("inspect_python", "../demo.py"))
        self.assertIn("traversal", text)

    async def test_symlink_escape_existing_and_missing_targets_match(self):
        link = self.root / "escape.py"
        link.symlink_to(self.outside / "private.py")
        existing = self.assert_safe_text(await self.call("inspect_python", "escape.py"))
        link.unlink()
        link.symlink_to(self.outside / "ghost.py")
        missing = self.assert_safe_text(await self.call("inspect_python", "escape.py"))
        self.assertEqual(existing, missing)
        self.assertNotIn("SECRET", existing)

    async def test_invalid_workspace(self):
        bad = str(self.root / "does-not-exist")
        with mock.patch.dict(os.environ, {"SAM_TOOLKIT_WORKSPACE": bad}):
            self.assertNotIn(bad, self.assert_safe_text(await self.call("inspect_python", "demo.py")))

    async def test_unset_workspace(self):
        with mock.patch.dict(os.environ):
            del os.environ["SAM_TOOLKIT_WORKSPACE"]
            text = self.assert_safe_text(await self.call("inspect_python", "demo.py"))
        self.assertIn("SAM_TOOLKIT_WORKSPACE", text)

    async def test_syntax_error_is_specific_tool_error(self):
        (self.root / "broken.py").write_text("def f(:\n", encoding="utf-8")
        self.assertIn("syntax error", self.assert_safe_text(await self.call("inspect_python", "broken.py")))

    async def test_malformed_and_oversized_csv_are_specific_tool_errors(self):
        (self.root / "bad.csv").write_text("x,y\n1,2,3\n", encoding="utf-8")
        (self.root / "wide.csv").write_text("h\n" + "x" * 200_000 + "\n", encoding="utf-8")
        self.assertIn("different number of fields", self.assert_safe_text(await self.call("inspect_csv", "bad.csv")))
        self.assertIn("Malformed CSV", self.assert_safe_text(await self.call("inspect_csv", "wide.csv")))

    async def test_unexpected_errors_stay_generic_and_are_logged(self):
        crash = RuntimeError(f"internal detail {self.root}")
        with mock.patch.object(server, "inspect_python_file", side_effect=crash):
            with self.assertLogs(level="ERROR"):
                text = self.assert_safe_text(await self.call("inspect_python", "demo.py"))
        self.assertNotIn("internal detail", text)


if __name__ == "__main__":
    unittest.main()
