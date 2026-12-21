# Contributing to MCP Output Probe

Start with the [study](examples/compatibility.md) and the
[measurement point](ARCHITECTURE.md#measurement-point). A useful report
distinguishes what the MCP server returned, what the client sent and
what evidence is missing.

## Verify a checkout

Use Python 3.11 or newer. Runtime code and tests use the standard library.
The build backend is pinned to a compatible range in `pyproject.toml`.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
mcp-output-probe self-test
mcp-output-probe inspect examples/responses.json --fixture
python -I examples/verify.py
python -I examples/verify.py --typed
```

Reinstall after editing. The CLI tests run the installed module outside
the checkout. GitHub Actions builds a wheel and runs the offline checks on
Ubuntu and macOS with Python 3.11 and 3.14.

## Reproduce or challenge a result

From the repository root, run `sh examples/reproduce.sh` for the published
baseline versions. Use `sh examples/reproduce.sh typed` for the
[schema-preserving comparison](examples/typed.md). Each invocation
installs the clients locally and writes raw data under
`captures/`. It needs npm access and loopback permission. To test another
version already on `PATH`, use a new directory for each comparison.

```sh
mkdir -p captures
run=$(mktemp -d "$PWD/captures/compare.XXXXXX")
python3 -m mcp_output_probe compare --opencode-mode both \
  --format jsonl --capture-dir "$run" > "$run/results.jsonl"
```

Include the OS, architecture, CLI versions, mode, case, client exit status,
fixture receipt and expected versus observed values in your issue. If
`execute` was used, include the exact synthetic program. Report an
unavailable trial as blocked or inconclusive. Do not count it as loss.

## Share minimal evidence

- Use a synthetic input. Keep raw requests, logs, credentials and client
  settings local. Never upload `captures/`.
- For each matched pair keep the call type, call ID, tool name, namespace
  if present, arguments or program and the result payload. Retain the
  model label, version, mode, case, receipt flags and exit status.
  For the typed study, keep the synthetic schema and returned result
  from the same trial. A second receipt invalidates the single-call claim.
- Remove unrelated input, generated IDs, paths, headers, instructions and
  tool catalogs. Normalize the endpoint URL. Inspect the reduced data by
  hand before sharing. The bundled [example](examples/compatibility.json)
  shows the resulting format.

## Change the probe

Keep parsing independent of process launch and network access. Add an
offline test for a new wire shape. Exercise both positive and negative
cases for evidence checks. Changes to a launcher or the scripted exchange
also need a live result or an explicit account of what prevented one.

When updating the report, state the controls and limitations, link each
row to its evidence and verify the exact published commands in a clean
checkout. Explain any changed expectation using the captured request.
