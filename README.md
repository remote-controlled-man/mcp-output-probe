# MCP Output Probe

Check which parts of an MCP tool result reach a model request. Use it to see
whether a client preserved a screenshot as an image, serialized it into text,
or omitted it before sending the next request.

The probe checks text, inline PNGs, and markers from `structuredContent` in
OpenAI Responses requests. It works offline with existing request JSON.

## Quick start

From this checkout, with Python 3.11 or newer:

```sh
python -m pip install .
mcp-output-probe inspect examples/responses.json --fixture
```

The example is a synthetic request with a valid PNG, ordinary text, and a
marker from the tool's JSON. The output reports `status: observed`,
`image: native`, `exact_png_count: 1`, and both markers present.
You can also run the same command from the checkout with
`python mcp_output_probe.py` in place of `mcp-output-probe`.

## Inspect a captured request

```sh
mcp-output-probe inspect request.json --call-id call_123 \
  --png expected.png --text-marker screenshot-ready --json-marker record-123
```

Pass a Responses request, an OpenCode HTTP recording with `interactions`, or
`-` for stdin. The command prints one JSON line per matching tool output.
`inconclusive` means the selected tool output was absent. `missing` means
the tool output was observed but no matching image was found.

With `--png`, the probe recognizes the expected image if it appears in the
next user message or if its Base64 appears as text. An image reference whose
bytes cannot be matched is reported as `different-or-referenced`. The JSON
marker checks whether a known value appears in visible tool text. It is a
presence check for that value.

## Compare the two clients locally

Use macOS or Linux with Codex and OpenCode V2 on `PATH` and permission to
listen on loopback. The probe runs a synthetic MCP server over stdio and a
scripted endpoint on `127.0.0.1`. It uses temporary client workspaces and
requires no real model or API key.

```sh
mcp-output-probe compare
mcp-output-probe inspect --fixture captures/*.json
```

`compare` runs three cases against each selected client. It prints a table,
reports client versions when available, and saves matched requests under
`captures/`. Use `--format jsonl` for machine-readable results.

| Case | MCP tool returns |
| --- | --- |
| `mixed` | Text, PNG, and `structuredContent` |
| `without-json` | The same text and PNG |
| `mirror-json` | The mixed result plus a text copy of the JSON |

Limit the comparison with `--client codex` or `--client opencode`. For a
single case, use `probe` with `--without-json` or `--mirror-json`. The
launchers exercise direct MCP calls. **Offline inspection is tested. Live
capture with both released clients is still experimental.**

The exit status is `0` when all requested inputs produced an observation,
including observations where content was lost. Status `2` indicates an error,
a blocked run, or a missing observation. A live observation requires both a
recorded call to the fixture and a matching result in a request to the mock.

## Development

Run `mcp-output-probe self-test` for the socket-free smoke checks. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the test command and module layout.

[MIT license](LICENSE)
