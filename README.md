# MCP Output Probe

**Which parts of an MCP tool result reach the next model request?**

A screenshot tool returns a caption, a PNG and JSON metadata. The tool runs
successfully, yet the next request may contain only the metadata. This
Python CLI checks what the client actually sent. It can inspect a saved
OpenAI Responses request offline or drive real CLIs against a local,
scripted endpoint. No model credentials are needed.

[Baseline](examples/compatibility.md) · [Keeping the schema](examples/typed.md) · [Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md)

## One result, three different requests

With the same `mixed` result, Codex forwarded **JSON**, OpenCode direct
forwarded **text and PNG**, and OpenCode Code Mode forwarded **PNG and JSON**.
Changing the tool's output format changed which items survived.

| MCP result | Codex CLI 0.179.0 · direct | OpenCode 2.6.6 · direct | OpenCode 2.6.6 · Code Mode |
| --- | --- | --- | --- |
| `mixed` · text, PNG, structured JSON | JSON | Text + PNG | PNG + JSON |
| `without-json` · text and PNG only | Text + PNG | Text + PNG | Text + PNG |
| `mirror-json` · mixed plus a text copy of JSON | JSON | **Text + PNG + JSON** | PNG + JSON |
| `text-json` · text, PNG, JSON as text only | **Text + PNG + JSON** | **Text + PNG + JSON** | **Text + PNG + JSON** |

Cells list the original content recovered in the matched tool output.
PNG means one byte-identical native image. JSON means the complete object
could be parsed. Code Mode used a fixed `execute` program that returned
the tool value. Other programs can yield different results.

When only the server can change, [`text-json`](examples/compatibility.md#implications-for-tool-authors)
worked across these paths at the cost of the typed result.

## Keep the schema and all three values

With control of the client, **one MCP call sufficed**. The
[second study](examples/typed.md) held `outputSchema` and
`structuredContent` fixed. We recovered the original caption, an exact
native PNG and a parseable copy of the object in the same tool output.

| Client | Tested way to keep all three |
| --- | --- |
| Codex 0.179.0 | Enable experimental Code Mode and [explicitly emit all three](examples/typed.md#codex-code-mode). |
| OpenCode 2.6.6 direct | Use `mirror-json` with no plugin, or use the plugin with `mixed`. |
| OpenCode 2.6.6 Code Mode | Keep Code Mode enabled and use the [fixture-specific plugin](mcp_output_probe/opencode_plugin/index.js) with the tested return program. |
| Codex 0.180.0-alpha.13 direct | Enable the experimental `mcp_direct_call_mixed_output` flag. This is a preview build. |

The OpenCode plugin is a scoped example for this fixture. It preserves the
object used by the script. These results depend on the client configuration
and program. The model request carries the JSON as text.

## Reproduce the studies

### 1. Verify the published evidence offline

Use Python 3.11+ from the root of this checkout or extracted source
archive. The original `v0.1.0` tag contains only the baseline. Check for
`examples/typed.json` before running the second study. The verifier uses only the
standard library to check the [baseline](examples/compatibility.json)
and the [schema-bearing calls](examples/typed.json).

```sh
python3 examples/verify.py
python3 examples/verify.py --typed
```

Expect `12/12` and `16/16` respectively. This checks agreement with the
reported observations, including the cases where the client omitted data.

### 2. Repeat the experiment with real clients

On macOS or Linux with Node.js, npm and loopback access, run

```sh
sh examples/reproduce.sh
sh examples/reproduce.sh typed
```

The script downloads the pinned CLIs into a fresh directory under
`captures/`, isolates their home directories and verifies the resulting
requests. The second command also installs the preview separately. See
[stable-only instructions](examples/typed.md#reproduction) to skip it.
The simulated provider listens only on
`127.0.0.1`. The experiment measures request construction. It cannot
measure a model's understanding of the content.

> [!CAUTION]
> Keep `captures/` private. Raw requests and diagnostic logs can contain
> local paths, instructions and conversation data. The public evidence
> includes only the synthetic call, its result and trial metadata.

## Use the CLI

Run `python3 -m mcp_output_probe` from the checkout, or install with
`python3 -m pip install .` in a virtual environment for the
`mcp-output-probe` command.

```sh
# Inspect the small bundled request, then the full study recording.
python3 -m mcp_output_probe inspect examples/responses.json --fixture
python3 -m mcp_output_probe inspect examples/compatibility.json --fixture

# Compare installed CLIs on PATH. Select both OpenCode routes explicitly.
python3 -m mcp_output_probe compare --opencode-mode both

# Run just the text-json case through OpenCode's default Code Mode.
python3 -m mcp_output_probe probe --client opencode --opencode-mode code --text-json
```

| Command | What it measures |
| --- | --- |
| `inspect` | Reads a request, an HTTP recording with `interactions`, or `-` for stdin. Emits JSON Lines. |
| `probe` | Runs one synthetic case. Defaults to `mixed`. Use `--without-json`, `--mirror-json` or `--text-json` to change it. |
| `compare` | Runs all four cases per selected route. Saves matched requests and supports `--format jsonl`. |
| `typed` | Runs two schema-bearing cases across six stable configurations. Use `--preview-codex PATH` to add four preview trials. Emits JSON Lines with fixture receipts. |
| `self-test` | Exercises the scripted Responses exchange in memory, without a network socket. |

For `probe` and `compare`, `--client` selects `codex`, `opencode` or
`both`. The probe defaults to direct calls for comparability with earlier
runs. OpenCode itself defaults to Code Mode. Live runs use the bundled
MCP fixture. To check your own tool, supply an existing request.

```sh
python3 -m mcp_output_probe inspect request.json --call-id call_123 \
  --png expected.png --text-marker screenshot-ready --json-marker record-123
```

### Read the result

- `observed` means a matching output was found. Live trials also require
  a scripted tool call and a fixture execution receipt.
- `missing` describes an image within an observed result. `inconclusive`
  means the evidence for the tool output itself is insufficient.
- `json_marker_visible` tests for a substring. Use the study verifier for
  exact checks of the published JSON, PNG and text.
- The inspection and live commands exit `0` when all requested observations
  were obtained, including observations of loss. Exit `2` indicates an
  error, blocked run or missing observation. The verifier exits `1` on
  disagreement. See the [classification rules](ARCHITECTURE.md#classification).

## Scope and citation

The studies cover two stable CLI releases, one Codex preview and a
small synthetic PNG. [Limitations](examples/compatibility.md#limitations)
include large payloads, other transports and model-selected programs.

If you use the evidence, cite [MCP Output Probe](CITATION.cff) with the
Git revision, client versions and execution paths. [MIT license](LICENSE).
