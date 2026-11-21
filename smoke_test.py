"""End-to-end MCP test: launches a REAL local server subprocess over stdio."""
import asyncio
import os
import sys
from pathlib import Path
from mcp import Client, StdioServerParameters

ROOT = Path(__file__).resolve().parent


async def main() -> None:
    env = dict(os.environ)
    env["SAM_TOOLKIT_WORKSPACE"] = str(ROOT / "examples")
    # Keep the smoke test fully offline: never register web search or pass a search key.
    for name in ("SAM_TOOLKIT_ENABLE_WEB_SEARCH", "SAM_TOOLKIT_ALLOW_LIVE_SEARCH",
                 "SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY", "OLLAMA_API_KEY"):
        env.pop(name, None)
    process = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "server.py")],
        env=env,
    )
    async with Client(process) as client:
        tools = await client.list_tools()
        names = sorted(tool.name for tool in tools.tools)
        print("Discovered tools:", names)
        assert "inspect_python" in names and "inspect_csv" in names
        assert "web_search" not in names, "web search must stay unregistered in the offline smoke test"
        required = {tool.name: set((tool.output_schema or {}).get("required", [])) for tool in tools.tools}
        assert required["inspect_python"] == {"file", "functions", "classes"}, required
        assert required["inspect_csv"] == {"file", "rows", "columns", "missing_values"}, required
        print("Typed output schemas published:", sorted(required))
        py = await client.call_tool("inspect_python", {"path": "demo.py"})
        assert not py.is_error, py.content
        assert any(item["name"] == "greet" for item in py.structured_content["functions"])
        print("Python tool result:", py.structured_content)
        csv_result = await client.call_tool("inspect_csv", {"path": "sales.csv"})
        assert not csv_result.is_error, csv_result.content
        assert csv_result.structured_content["rows"] == 3
        print("CSV tool result:", csv_result.structured_content)
        blocked = await client.call_tool("inspect_python", {"path": "../server.py"})
        assert blocked.is_error, blocked.content
        print("Traversal rejected:", blocked.is_error)
        print("PASS: real MCP stdio discovery, 2 tool calls, traversal rejection")


if __name__ == "__main__":
    asyncio.run(main())
