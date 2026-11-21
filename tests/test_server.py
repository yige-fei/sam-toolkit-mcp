"""MCP adapter tests: an in-process MCP client talks to the real server object."""
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from jsonschema.validators import validator_for  # already required by the mcp package
from mcp import Client
from sam_toolkit import inspect_python_file, search_tools, summarize_csv

sys.path.insert(0, str(Path(__file__).resolve().parent))  # shared fakes live in test_search.py
from test_search import (EXPECTED_HITS, FAKE_KEY, LIVE_ENV, SAMPLE_RESULTS, SEARCH_ENV_NAMES,  # noqa: E402
                         FakeResponse, NetworkGuard, http_error, ollama_body)

# Web-search settings from the developer's shell must not change which tools these tests see.
for _name in SEARCH_ENV_NAMES:
    os.environ.pop(_name, None)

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


def resolve(schema, root_schema):
    """Follow local "$ref" pointers so tests do not depend on generated definition names."""
    while "$ref" in schema:
        node = root_schema
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        schema = node
    return schema


class OutputSchemaTests(unittest.IsolatedAsyncioTestCase):
    """Published output schemas are precise and match what the tools actually return."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "sample.py").write_text(
            "import asyncio\n\n"
            "def plain():\n    pass\n\n"
            "async def fetch():\n    pass\n\n"
            "class Service:\n    def start(self):\n        pass\n\n    async def stop(self):\n        pass\n",
            encoding="utf-8",
        )
        (self.root / "data.csv").write_text("name,score\nAda,\nGrace,9\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"SAM_TOOLKIT_WORKSPACE": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    async def list_tools(self):
        async with Client(server.mcp) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    def assert_property(self, root_schema, name, json_type):
        prop = resolve(root_schema["properties"][name], root_schema)
        self.assertEqual(prop.get("type"), json_type, f"{name}: {prop}")
        return prop

    async def test_both_tools_publish_meaningful_object_schemas(self):
        tools = await self.list_tools()
        expected = {
            "inspect_python": {"file", "functions", "classes"},
            "inspect_csv": {"file", "rows", "columns", "missing_values"},
        }
        self.assertEqual(set(tools), set(expected))
        for name, keys in expected.items():
            schema = tools[name].output_schema
            self.assertIsNotNone(schema, name)
            self.assertEqual(schema.get("type"), "object")
            self.assertEqual(set(schema.get("required", [])), keys)
            self.assertEqual(set(schema.get("properties", {})), keys)

    async def test_python_schema_declares_nested_types(self):
        schema = (await self.list_tools())["inspect_python"].output_schema
        self.assert_property(schema, "file", "string")
        functions = self.assert_property(schema, "functions", "array")
        function = resolve(functions["items"], schema)
        self.assertEqual(set(function["required"]), {"name", "line", "async"})
        for key, json_type in {"name": "string", "line": "integer", "async": "boolean"}.items():
            self.assert_property(function, key, json_type)
        classes = self.assert_property(schema, "classes", "array")
        cls = resolve(classes["items"], schema)
        self.assertEqual(set(cls["required"]), {"name", "line", "methods"})
        self.assert_property(cls, "name", "string")
        self.assert_property(cls, "line", "integer")
        methods = self.assert_property(cls, "methods", "array")
        self.assertEqual(methods["items"].get("type"), "string")

    async def test_csv_schema_declares_value_types(self):
        schema = (await self.list_tools())["inspect_csv"].output_schema
        self.assert_property(schema, "file", "string")
        self.assert_property(schema, "rows", "integer")
        columns = self.assert_property(schema, "columns", "array")
        self.assertEqual(columns["items"].get("type"), "string")
        missing = self.assert_property(schema, "missing_values", "object")
        self.assertEqual(missing["additionalProperties"].get("type"), "integer")

    async def test_structured_content_preserves_results_and_satisfies_schema(self):
        tools = await self.list_tools()
        cases = [
            ("inspect_python", "sample.py", inspect_python_file(self.root, "sample.py")),
            ("inspect_csv", "data.csv", summarize_csv(self.root, "data.csv")),
        ]
        # Spot-check the library output itself so this test is not comparing two wrong values.
        self.assertEqual(cases[0][2], {
            "file": "sample.py",
            "functions": [{"name": "plain", "line": 3, "async": False}, {"name": "fetch", "line": 6, "async": True}],
            "classes": [{"name": "Service", "line": 9, "methods": ["start", "stop"]}],
        })
        self.assertEqual(cases[1][2], {
            "file": "data.csv", "rows": 2, "columns": ["name", "score"], "missing_values": {"name": 0, "score": 1},
        })
        async with Client(server.mcp) as client:
            for tool, path, library_result in cases:
                result = await client.call_tool(tool, {"path": path})
                self.assertFalse(result.is_error, tool)
                self.assertEqual(result.structured_content, library_result)
                self.assertEqual(json.loads(result.content[0].text), library_result)
                schema = tools[tool].output_schema
                validator_for(schema)(schema).validate(result.structured_content)

    async def test_invalid_paths_still_return_tool_errors(self):
        async with Client(server.mcp) as client:
            for tool, path in [("inspect_python", "../x.py"), ("inspect_python", "nope.py"),
                               ("inspect_csv", "../x.csv"), ("inspect_csv", "nope.csv")]:
                result = await client.call_tool(tool, {"path": path})
                self.assertTrue(result.is_error, (tool, path))
                self.assertIsNone(result.structured_content)


class WebSearchToolTests(unittest.IsolatedAsyncioTestCase):
    """The opt-in web_search MCP tool. HTTP is mocked and sockets are guarded."""

    def setUp(self):
        self.guard = NetworkGuard()
        self.guard.install(self)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in SEARCH_ENV_NAMES:
            os.environ.pop(name, None)
        search_tools._recent_calls.clear()
        self.addCleanup(search_tools._recent_calls.clear)
        patcher = mock.patch.object(search_tools, "_open_url")
        self.open_url = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.load_server, False)  # leave the default (disabled) server for other tests

    def tearDown(self):
        self.assertEqual(self.guard.attempts, [], "real network access was attempted")

    def load_server(self, register_web_search: bool):
        """Re-import server.py the way an MCP host would start it, with or without the opt-in flag."""
        with mock.patch.dict(os.environ):
            os.environ.pop("SAM_TOOLKIT_ENABLE_WEB_SEARCH", None)
            if register_web_search:
                os.environ["SAM_TOOLKIT_ENABLE_WEB_SEARCH"] = "1"
            importlib.reload(server)
        return server.mcp

    async def list_tools(self, mcp_server):
        async with Client(mcp_server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    async def search(self, mcp_server, arguments):
        async with Client(mcp_server) as client:
            return await client.call_tool("web_search", arguments)

    async def test_not_registered_by_default_even_with_key_and_live_flags(self):
        os.environ.update(LIVE_ENV)
        self.assertEqual(set(await self.list_tools(self.load_server(False))), {"inspect_python", "inspect_csv"})

    async def test_registration_alone_does_not_enable_network_access(self):
        mcp_server = self.load_server(True)
        self.assertIn("web_search", await self.list_tools(mcp_server))
        result = await self.search(mcp_server, {"query": "python"})
        self.assertTrue(result.is_error)
        self.assertIn("locked", result.content[0].text)
        self.assertIn("no request was sent", result.content[0].text)
        self.open_url.assert_not_called()

    async def test_registration_plus_api_key_still_blocked_without_live_flags(self):
        mcp_server = self.load_server(True)
        os.environ["OLLAMA_API_KEY"] = FAKE_KEY
        with mock.patch.object(search_tools, "LIVE_SEARCH_RELEASED", True):
            result = await self.search(mcp_server, {"query": "python"})
        self.assertTrue(result.is_error)
        self.assertIn("SAM_TOOLKIT_ALLOW_LIVE_SEARCH", result.content[0].text)
        self.open_url.assert_not_called()

    async def test_schemas_for_new_and_existing_tools(self):
        tools = await self.list_tools(self.load_server(True))
        self.assertEqual(set(tools), {"inspect_python", "inspect_csv", "web_search"})
        inputs = tools["web_search"].input_schema
        self.assertEqual(set(inputs["properties"]), {"query", "max_results"})
        self.assertEqual(inputs["required"], ["query"])
        self.assertEqual(inputs["properties"]["query"].get("type"), "string")
        self.assertEqual(inputs["properties"]["max_results"].get("type"), "integer")
        self.assertEqual(inputs["properties"]["max_results"].get("default"), 5)
        output = tools["web_search"].output_schema
        self.assertEqual(set(output["required"]), {"query", "provider", "results"})
        results = resolve(output["properties"]["results"], output)
        self.assertEqual(results.get("type"), "array")
        hit = resolve(results["items"], output)
        self.assertEqual(set(hit["required"]), {"title", "url", "snippet"})
        for key in ("title", "url", "snippet"):
            self.assertEqual(resolve(hit["properties"][key], output).get("type"), "string")
        self.assertEqual(set(tools["inspect_python"].output_schema["required"]), {"file", "functions", "classes"})
        self.assertEqual(set(tools["inspect_csv"].output_schema["required"]), {"file", "rows", "columns", "missing_values"})

    async def test_simulated_live_call_returns_typed_structured_content(self):
        mcp_server = self.load_server(True)
        tools = await self.list_tools(mcp_server)
        os.environ.update(LIVE_ENV)
        self.open_url.return_value = FakeResponse(ollama_body(SAMPLE_RESULTS))
        with mock.patch.object(search_tools, "LIVE_SEARCH_RELEASED", True):
            result = await self.search(mcp_server, {"query": "python typeddict", "max_results": 2})
        expected = {"query": "python typeddict", "provider": "ollama", "results": EXPECTED_HITS}
        self.assertFalse(result.is_error, result.content)
        self.assertEqual(result.structured_content, expected)
        self.assertEqual(json.loads(result.content[0].text), expected)
        schema = tools["web_search"].output_schema
        validator_for(schema)(schema).validate(result.structured_content)
        self.open_url.assert_called_once()
        self.assertNotIn(FAKE_KEY, result.content[0].text)

    async def test_expected_failures_become_mcp_tool_errors(self):
        mcp_server = self.load_server(True)
        os.environ.update(LIVE_ENV)
        self.open_url.side_effect = http_error(429)
        with mock.patch.object(search_tools, "LIVE_SEARCH_RELEASED", True):
            invalid = await self.search(mcp_server, {"query": "   "})
            limited = await self.search(mcp_server, {"query": "python"})
        self.assertTrue(invalid.is_error)
        self.assertIn("must not be empty", invalid.content[0].text)
        self.assertTrue(limited.is_error)
        self.assertIn("rate limit or quota", limited.content[0].text)
        self.assertNotIn(FAKE_KEY, limited.content[0].text)
        self.open_url.assert_called_once()  # the invalid query never reached HTTP; the 429 was not retried


if __name__ == "__main__":
    unittest.main()
