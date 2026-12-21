# Can one MCP call keep its schema, caption, PNG and JSON?

MCP Output Probe contributors · 21 December 2026 UTC · Software 0.2.0

[Baseline](compatibility.md) · [Paired evidence](typed.json) · [Verifier](verify.py) · [Live replication](reproduce.sh) · [Architecture](../ARCHITECTURE.md)

## Finding

**Yes, with client cooperation.** One call to the same MCP tool delivered
the original caption, PNG and complete JSON to both clients' next Responses
requests. The server kept its original `outputSchema` and `structuredContent`.
Stable Codex used a fixed Code Mode program. OpenCode's default Code Mode
used a local plugin. OpenCode direct also worked without a plugin when the
server included a text copy of the JSON.

The two schema-bearing server formats alone did not solve all three
baseline paths. This study measures what leaves the client. The captured
requests carry JSON **as text** when it survives. We make no claim that
the Responses provider receives an MCP schema or validates the JSON.

## Method

We crossed two server formats with eight client configurations. Each trial
used the [original fixture](../mcp_output_probe/fixture.py), the same
prompt and a local scripted Responses endpoint. No model was called.
Each client process ran in a fresh working directory. See the
[baseline controls](compatibility.md#protocol-and-controls).

- `mixed` sends the caption and native image in `content`, plus the object
  in `structuredContent`.
- `mirror-json` adds a text block containing a serialization of that same
  object. This follows the [MCP compatibility recommendation](https://modelcontextprotocol.io/specification/2026-07-28/server/tools#structured-content).

Both advertise the [same object schema](typed.json#L14) with required
integer fields `width`, `height` and a string `marker`. Neither adds the
caption or image to the JSON. Each result has the same structured value.

```json
{"width": 1, "height": 1, "marker": "mcp-output-probe-json"}
```

The verifier requires exactly one invocation receipt per trial. It checks
the schema observed during tool discovery and the entire synthetic result
against a reference independent of the launcher. It then checks version,
successful exit, scripted call, call ID, exact arguments or program, and
the matched output. The caption must occur once as an exact line, the
native image must decode to the original 69 PNG bytes, and the JSON line
must parse to the exact object with scalar types intact. The verifier
ignores client timing headers. Repeated values and duplicate JSON keys
fail the check. A fixture that cannot write its receipt stops before
returning a successful tool result.

## Results

Each cell links to the corresponding trial. **All** means the caption,
native PNG and JSON passed together. The other cells list what survived.

| Client | Route | `mixed` | `mirror-json` |
| --- | --- | --- | --- |
| Codex 0.179.0 | Direct | [JSON](typed.json#L3) | [JSON](typed.json#L75) |
| Codex 0.179.0 | Code Mode with explicit output | [**All**](typed.json#L151) | [**All**](typed.json#L240) |
| OpenCode 2.6.6 | Direct | [Text + PNG](typed.json#L333) | [**All**](typed.json#L414) |
| OpenCode 2.6.6 | Direct with plugin | [**All**](typed.json#L503) | [**All**](typed.json#L588) |
| OpenCode 2.6.6 | Code Mode | [PNG + JSON](typed.json#L677) | [PNG + JSON](typed.json#L758) |
| OpenCode 2.6.6 | Code Mode with plugin | [**All**](typed.json#L843) | [**All**](typed.json#L928) |
| Codex 0.180.0-alpha.13 | Direct, flag off | [JSON](typed.json#L1017) | [JSON](typed.json#L1089) |
| Codex 0.180.0-alpha.13 | Direct, flag on | [**All**](typed.json#L1165) | [**All**](typed.json#L1255) |

The initial run and a fresh installation agreed in all 16
cells. Seven of the twelve stable trials and two of the four preview
trials retained all three values. These counts describe the chosen
configurations and do not estimate success rates in the field.

## How to preserve all three

### Codex Code Mode

[Codex 0.179.0 direct conversion](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/protocol/src/models.rs#L2507-L2541)
selects serialized structured output for this fixture. Adding more
ordinary content blocks does not change that selection.

The stable binary lists `code_mode` as under development. We passed
`--enable code_mode` to `codex exec` and sent the following program to
the advertised custom `exec` tool.

```js
const r = await tools.mcp__fixtureprobe__read_probe({})
text(r.content[0].text)
image(r.content[1])
text(r.structuredContent)
```

This uses the fixture's known block order. It emits the structured
object once even when a text fallback exists. The [captured output](typed.json#L214)
contains separate text, image and JSON blocks. Enabling the feature alone
does not ensure that a model will choose this program.

### OpenCode

For direct calls, prefer `mirror-json` if the server can add the fallback.
For `mixed`, the [example plugin](../mcp_output_probe/opencode_plugin/index.js)
appends a serialization of the structured value to the two original
blocks. It leaves the existing mirror alone.

For [default Code Mode](https://opencode.ai/docs/mcp-servers/), both
the control and treatment omit `codemode` and use exactly this program.

```js
return await tools.fixtureprobe.read_probe({})
```

OpenCode [selects the structured return value](https://github.com/anomalyco/opencode/blob/v2.6.6/packages/core/src/tool/mcp.ts#L137-L149)
and [collects files separately](https://github.com/anomalyco/opencode/blob/v2.6.6/packages/core/src/codemode/tool.ts#L884-L910).
The caption is absent from that value. The plugin uses the
[after-execution hook](https://opencode.ai/docs/build/plugins/server#tools)
twice within the same invocation.

1. On the nested fixture call it attaches the original caption to the
   call's metadata. The JavaScript return value stays an object.
2. On the outer `execute` call it checks the exact program and the single
   completed tool row, then prepends that row's caption to the output.
   The existing JSON and file remain in place. See the
   [result on the wire](typed.json#L906).

Only the treatment loads the plugin. It runs inside the test client's
temporary configuration. **This is a fixture-specific adapter.** Its
tool name, program and block checks deliberately limit which results
it can modify. A different tool needs its own mapping and tests.
Only carry captions intended for model visibility in metadata.

### Codex direct preview

The [preview build](https://github.com/openai/codex/releases/tag/rust-v0.180.0-alpha.13)
exposes [mixed direct output](https://github.com/openai/codex/pull/68392).
With the same executable and fixture, adding
`--enable mcp_direct_call_mixed_output` changed both direct outputs
from JSON alone to all three values. The mirror appeared once. The
0.179.0 stable binary did not list this flag.

## Reproduction

We used macOS 26.7.3 arm64, Python 3.12.14, Node.js 24.21.0 and npm
11.19.0. From this checkout, use Python 3.11 or later.

```sh
# Offline, using the included receipts and request pairs
python3 examples/verify.py --typed

# Live, including a separate installation of the Codex preview
sh examples/reproduce.sh typed
```

Expect `16/16` for agreement with the table, including controls that lost
data. To repeat only the stable trials with the pinned stable clients
already on PATH, run the following in a clean test environment.

```sh
umask 077
mkdir -p captures
run=$(mktemp -d "$PWD/captures/typed.XXXXXX")
python3 -m mcp_output_probe typed --capture-dir "$run/requests" > "$run/results.jsonl"
python3 examples/verify.py --typed --stable-only "$run/results.jsonl"
```

The stable ledger must contain exactly 12 cells. The full script installs
the clients under `captures/`, isolates their home directories and adds
the preview via `--preview-codex PATH`. Keep the raw directory private.
The [reduced evidence](typed.json) retains the synthetic receipts and
matched pairs from the first full run. It omits host paths, generated
item IDs, other input and tool inventories. Repeat the live experiment
to test client behavior independently.

During a separate release check, both Codex version probes returned no
version. The verifier rejected the run even though the calls produced
outputs. We excluded it. A controlled 5.3-second startup reproduced the
missing version under the previous five-second limit. The cause of the
original failure is uncertain. The version check now allows 30 seconds
and reports failures. Exact version matching is still required.

## Limits

One small PNG, one caption and one flat object were tested per call.
The experiment does not establish delivery for large or reordered
payloads, multiple tools, arbitrary programs, desktop apps or model
interpretation. A fixed script selected each route. The OpenCode plugin
depends on this version's call metadata. Preview behavior may change.
