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

- macOS terminal, Python 3.12+ (typed MCP output schemas rely on 3.12's `typing.TypedDict`)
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

## Error handling

Expected problems (a missing file, a path outside the workspace, a Python
syntax error, a malformed CSV, a blank workspace setting, and so on) raise
`SamToolkitError`. Its message names files only by the relative path you passed
in and never includes absolute filesystem paths. A missing file and a symlink
pointing outside the workspace give the same message, so error text cannot be
used to probe for files outside the workspace.

From Python:

```python
from sam_toolkit import SamToolkitError, inspect_python_file

try:
    result = inspect_python_file("examples", "demo.py")
except SamToolkitError as exc:
    print("Could not inspect:", exc)
```

`SamToolkitError` is a subclass of `ValueError`, so older code that catches
`ValueError` keeps working.

Through MCP, `server.py` turns a `SamToolkitError` into a tool error: the client
receives a result with `isError: true` and text such as
`Error executing tool inspect_python: File is missing or outside the workspace: nope.py`.
Any other exception is treated as a bug: the client sees only a generic
`Error executing tool <name>` message, and the full traceback is logged on the
server's stderr.

### Known limitations

- **No operating-system sandbox.** The checks are ordinary Python path checks
  that run in your user account; they are not a container or permission jail.
- **Not race-free.** A file could be swapped between the check and the read.
- **Everything in the workspace is readable.** Any `.py` or `.csv` file inside
  it, including ones that contain secrets, can be returned to the client.
- **Some message text comes from the file itself.** Python syntax errors and
  CSV parsing errors repeat the parser's message, which can quote small parts
  of the file's content.
- **Server logs may contain absolute paths.** Tracebacks for unexpected errors
  are written to the server's stderr; treat those logs as private.

## Typed results and output schemas

Each library function declares the shape of its result with a **`TypedDict`**:
a standard-library way to describe "a plain `dict` with these keys and these
value types". The results are still ordinary dictionaries.

| Function | Result type | Keys |
|---|---|---|
| `inspect_python_file` | `PythonInspectionResult` | `file`, `functions` (list of `PythonFunctionInfo`: `name`, `line`, `async`), `classes` (list of `PythonClassInfo`: `name`, `line`, `methods`) |
| `summarize_csv` | `CsvSummary` | `file`, `rows`, `columns`, `missing_values` |

```python
from sam_toolkit import CsvSummary, summarize_csv

summary: CsvSummary = summarize_csv("examples", "sales.csv")
print(summary["rows"])  # 3
```

**Output schemas.** When an MCP client lists tools, each tool advertises a
JSON Schema for its result (`outputSchema`). The MCP SDK builds it from the
`TypedDict` return annotations in `server.py`, so clients and LLM hosts can see
exactly which fields come back and their types, instead of "some object".

**The library still works without MCP.** The types use only the standard
`typing` module; importing `sam_toolkit` loads no MCP or pydantic code.

**Type hints are not runtime checks.** Python does not enforce a `TypedDict`
when the function runs; tools such as mypy or pyright check it while you
develop. Validation happens only at the MCP boundary: the server checks each
result against the schema before sending it (a missing or wrong-typed field
becomes a generic tool error), and the official MCP client checks the result
against the advertised schema. Note that a key *not* declared in the type is
silently dropped from the structured result, which is why the tests compare
structured results with the library's own output.

## Project tree

```
sam-toolkit-mcp/
├── pyproject.toml
├── README.md
├── server.py             # thin MCP wrapper
├── smoke_test.py         # real MCP stdio client -> server test
├── src/sam_toolkit/
│   ├── __init__.py
│   ├── errors.py          # SamToolkitError
│   ├── filesystem.py      # workspace checks
│   ├── code_tools.py      # pure Python library
│   └── data_tools.py      # pure Python library
├── examples/
│   ├── demo.py
│   └── sales.csv
└── tests/
    ├── test_core.py       # library tests
    └── test_server.py     # in-process MCP adapter tests
```

## Next steps after successful tests

1. Start a Git repository here (`git init`), commit this working baseline.
2. Add library functions + tests first, then expose approved ones as MCP tools.
3. Add an MCP client adapter into LocalCodePilot *only after reviewing its
   current tool-dispatch/approval architecture*, and keep existing tests green.
4. Only then experiment with Qwen/Ollama tool selection (model support and
   success vary; MCP alone doesn't make Ollama auto-discover tools).
