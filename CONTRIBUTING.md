# Contributing

Use Python 3.11 or newer. The package and tests use the standard library.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
mcp-output-probe self-test
```

Reinstall after editing if you want to test the installed command. To run the
working tree directly, use `python mcp_output_probe.py --help`.

The [request inspector](mcp_output_probe/responses_payload.py) is pure
Python, the [fixture](mcp_output_probe/fixture.py) speaks MCP over stdio,
and the [live runner](mcp_output_probe/live.py) drives the clients and
captures their Responses requests. Keep request classification independent of
subprocesses and network access so it can be tested offline.

For a compatibility report, include each client's version, the fixture case,
and the observed classification. A client that did not forward the fixture's
tool result should be reported as inconclusive. Use a minimal synthetic request
when sharing evidence. Real request files can contain conversation and tool data.
