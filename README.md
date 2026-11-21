# SamToolkit — Reusable Python Library + MCP server

This fresh starter was written for the local Apple Silicon / Python 3.12 workflow.
It does **not** modify LocalCodePilot, MiniFinLM, or earlier MCP experiments.

The architecture is **core library -> thin MCP adapter -> MCP client (later LLM host)**.

## Where to put it

Download `SamToolkit_Fresh_Start.zip` to Downloads. Extract into
`~/MCP-Toolbox` so the resulting repository is at:
`~/MCP-Toolbox/sam-toolkit-mcp`.

**Avoid extracting the ZIP inside LocalCodePilot or MiniFinLM.**

## Prerequisites

- macOS terminal, Python 3.11+ (Python 3.12 recommended)
- Internet access once to install Python dependencies
- No Docker, Node.js, Ollama, or cloud accounts needed for core tests or MCP smoke test

```bash
mkdir -p ~/MCP-Toolbox
unzip ~/Downloads/SamToolkit_Fresh_Start.zip -d ~/MCP-Toolbox
cd ~/MCP-Toolbox/sam-toolkit-mcp
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
python -m unittest discover -s tests -v
python smoke_test.py
```

`pip install -e .` installs the Python package in editable mode and installs
`mcp>=2,<3`. The `smoke_test.py` launches `server.py` using the MCP SDK client
and verifies real stdio MCP tool discovery, two tool calls, and rejection of a
`../` traversal attempt.

## Try the library *without* MCP

```bash
python -c 'from sam_toolkit import inspect_python_file; print(inspect_python_file("examples", "demo.py"))'
```

## Run it as an MCP server

For standalone debug, with a host such as MCP Inspector:

```bash
export SAM_TOOLKIT_WORKSPACE="$PWD/examples"
# `python server.py` runs a stdio MCP server and will look idle until a client speaks.
python server.py
```

Press Ctrl+C to exit. MCP clients should launch the server as a subprocess;
no browser URL or port is required. The Python smoke test does this for you.

### Optional MCP Inspector UI

If you already have a recent Node.js and npx installed, you may run:

```bash
export SAM_TOOLKIT_WORKSPACE="$PWD/examples"
npx @modelcontextprotocol/inspector python server.py
```

Open the URL printed by Inspector, select tools, and call:
- `inspect_python` with `{"path":"demo.py"}`
- `inspect_csv` with `{"path":"sales.csv"}`

Newer Inspector versions may require Node.js 22.19+.

## Exposed tools

- `inspect_python`: parse top-level functions/classes using AST without executing source code.
- `inspect_csv`: summarize rows, columns, and missing values of a small CSV.

Both tools accept **relative paths only** within an explicitly selected
`SAM_TOOLKIT_WORKSPACE`. They never write to the workspace. Files are limited
to 1 MB. The path check protects against basic traversal/symlink escapes,
but it is not an operating-system sandbox and should not be treated as a
race-free guarantee against a malicious local actor.

Do not use this starter to give an untrusted host access to secrets or private
repos. When integrating with LocalCodePilot, preserve its current dispatcher,
permission checks, citation validator, and approved workflow boundaries.

## Project tree

```
sam-toolkit-mcp/
├── pyproject.toml
├── README.md
├── server.py             # thin MCP wrapper
├── smoke_test.py         # real MCP stdio client -> server test
├── src/sam_toolkit/
│   ├── __init__.py
│   ├── filesystem.py      # workspace checks
│   ├── code_tools.py      # pure Python library
│   └── data_tools.py      # pure Python library
├── examples/
│   ├── demo.py
│   └── sales.csv
└── tests/
    └── test_core.py
```

## Next steps after successful tests

1. Start a Git repository here (`git init`), commit this working baseline.
2. Add library functions + tests first, then expose approved ones as MCP tools.
3. Add an MCP client adapter into LocalCodePilot *only after reviewing its
   current tool-dispatch/approval architecture*, and keep existing tests green.
4. Only then experiment with Qwen/Ollama tool selection (model support and
   success vary; MCP alone doesn't make Ollama auto-discover tools).
