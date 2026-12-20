# What survives an MCP tool call?

**A controlled comparison of text, PNG images and JSON in OpenAI Responses requests**

MCP Output Probe contributors · 20 December 2026 UTC · Software 0.1.0

[Evidence](compatibility.json) · [Independent verifier](verify.py) · [Live replication](reproduce.sh) · [Implementation](../ARCHITECTURE.md)

## Abstract

We sent the same four synthetic tool results through three execution paths
in Codex CLI 0.179.0 and OpenCode 2.6.6. A local scripted endpoint recorded
the request each client made after a successful tool call. When the tool
returned a caption, a PNG and a structured object, the three paths retained
three different subsets. Only one of the tested formats preserved all three
values across all paths. It encoded the object as text and omitted the
structured result and output schema. This trades a typed MCP contract for
consistent delivery in these particular requests.

## Questions and design

1. Does an identical MCP result produce the same model input across clients
   and across direct and Code Mode calls within OpenCode?
2. Does adding a text copy of structured JSON preserve both the caption
   and the image?
3. Can a single format deliver all three values in this comparison?

The unit of observation is one matched tool output in an outgoing Responses
request. We used a **3 × 2 × 2** design. The execution path varies across
three levels. Two binary factors vary independently in the fixture.

| Case | Structured result and output schema | JSON copy in a text block |
| --- | --- | --- |
| `mixed` | Yes | No |
| `without-json` | No | No |
| `mirror-json` | Yes | Yes |
| `text-json` | No | Yes |

Every case begins with the same text block and the same PNG. The optional
text copy follows the PNG. The schema and structured result change together
because declaring a schema requires the tool to supply a matching structured
result under the [MCP tools specification](https://modelcontextprotocol.io/specification/2026-07-28/server/tools#output-schema).
The specification recommends a serialized text fallback when structured
data is returned. `mixed` deliberately omits that fallback to measure the
effect of adding it in `mirror-json`.

### Execution paths

| Path | Exact intervention | What the mock requests |
| --- | --- | --- |
| Codex CLI 0.179.0 · direct | `codex exec`, ephemeral workspace, read-only sandbox, fixture-specific approval | `function_call` for `mcp__fixtureprobe.read_probe` |
| OpenCode 2.6.6 · direct | `opencode run --standalone`, `codemode: false`, `execute` denied | `function_call` for `fixtureprobe_read_probe` |
| OpenCode 2.6.6 · Code Mode | Same CLI, server `codemode` omitted and no `execute` override | `custom_tool_call` for the advertised `execute` tool |

[OpenCode defaults to Code Mode](https://opencode.ai/docs/mcp-servers/).
The mock supplies exactly this JavaScript program for every Code Mode trial.

```js
return await tools.fixtureprobe.read_probe({})
```

The program returns the tool value without selecting fields, printing
the object or reconstructing the image. The direct and Code Mode paths
differ in tool exposure, permissions and invocation. Their contrast
measures those paths as a whole. A different program could return different
information.

### Protocol and controls

The [fixture](../mcp_output_probe/fixture.py) runs over stdio. Each trial
starts a new client process, temporary workspace and loopback endpoint.
The prompt, tool arguments (`{}`), tool identity and model identifier
(`gpt-5.5`) are fixed. The [mock](../mcp_output_probe/live.py) uses HTTP
and server-sent events to request the tool, then ends the exchange with
`OK`. No inference takes place. A client may submit ancillary requests.

We require a successful client exit, a scripted call, an execution receipt
written by the fixture and a matching call/result pair with ID
`call_mcp_output_probe`. The ID is reused across isolated trials. If these
checks fail, the trial cannot establish that any item was lost.

The [verifier](verify.py) reads the captured outputs independently of the
CLI's marker classifier. It checks the pinned versions, call type, argument
or program, uniqueness of each cell and these three endpoints.

| Endpoint | Criterion |
| --- | --- |
| Text | The exact line `mcp-output-probe-text` occurs once. A client timing header is excluded. |
| PNG | One native `input_image` decodes to exactly the fixture's 69 bytes. The 1×1 PNG has SHA-256 `b1ff9c8ea3a780bad09b346c423d2d0e46815926879b18e841d928376a946640`. |
| JSON | One complete JSON line parses to the expected object, with matching keys, values and scalar types. Key order and whitespace may differ. |

A combined text block can satisfy both text and JSON criteria. An image
encoded in plain text cannot satisfy the native PNG criterion. The study
checks retained values, not block boundaries or formatting.

## Results

The first run and a fresh installation produced identical classifications
in all 12 cells. These repetitions check reproducibility under fixed
conditions. They do not estimate how often users encounter data loss.
Each row links to the corresponding excerpt in the first run. A dash
means the fixture supplied no JSON.

| # | Client and path | Case | Text | Native PNG | JSON |
| ---: | --- | --- | --- | --- | --- |
| [1](compatibility.json#L3) | Codex · direct | `mixed` | Missing | Missing | Yes |
| [2](compatibility.json#L33) | Codex · direct | `without-json` | Yes | Exact | — |
| [3](compatibility.json#L77) | Codex · direct | `mirror-json` | Missing | Missing | Yes |
| [4](compatibility.json#L107) | Codex · direct | `text-json` | Yes | Exact | Yes |
| [5](compatibility.json#L155) | OpenCode · direct | `mixed` | Yes | Exact | Missing |
| [6](compatibility.json#L194) | OpenCode · direct | `without-json` | Yes | Exact | — |
| [7](compatibility.json#L233) | OpenCode · direct | `mirror-json` | Yes | Exact | Yes |
| [8](compatibility.json#L276) | OpenCode · direct | `text-json` | Yes | Exact | Yes |
| [9](compatibility.json#L319) | OpenCode · Code Mode | `mixed` | Missing | Exact | Yes |
| [10](compatibility.json#L358) | OpenCode · Code Mode | `without-json` | Yes | Exact | — |
| [11](compatibility.json#L397) | OpenCode · Code Mode | `mirror-json` | Missing | Exact | Yes |
| [12](compatibility.json#L436) | OpenCode · Code Mode | `text-json` | Yes | Exact | Yes |

**The same result produced three different outputs.** In `mixed`, Codex
sent JSON only. OpenCode direct sent the caption and image. OpenCode Code
Mode sent the image and JSON. The missing caption in Code Mode matters
when the text carries instructions or qualifications absent from the JSON.

**Mirroring helped one path.** Comparing `mixed` and `mirror-json` changes
only the extra text block. OpenCode direct gained the object. Neither of the
other paths recovered the missing caption, and Codex still omitted the PNG.

**The text-only encoding of JSON worked across all three paths.** In
`text-json`, the direct clients retained separate text blocks. OpenCode
Code Mode combined the caption and serialized object on successive lines
and sent the PNG as an image. The same three values reached all three paths.

## Implications for tool authors

When all three values must reach these model requests and an MCP schema is
optional, consider this complete `tools/call` result. Do not declare an
`outputSchema` for this variant.

```json
{
  "content": [
    {"type": "text", "text": "mcp-output-probe-text"},
    {"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"},
    {"type": "text", "text": "{\"width\": 1, \"height\": 1, \"marker\": \"mcp-output-probe-json\"}"}
  ],
  "isError": false
}
```

This loses the machine-readable `structuredContent` field. If application
code depends on a schema, preserve that contract and evaluate a separate
tool or an explicit client adapter. No tested schema-bearing case
preserved all three values across the three paths.

## Interpretation and related work

- [Codex #10334](https://github.com/openai/codex/issues/10334) describes
  missing screenshots. The [0.179.0 conversion code](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/protocol/src/models.rs#L2519-L2541)
  prefers non-null structured output in the tested case. [PR #68392](https://github.com/openai/codex/pull/68392)
  added an opt-in mixed-output path upstream. That separate path was not
  exercised here. Recheck the version and flag before extrapolating.
- [OpenCode #64837](https://github.com/anomalyco/opencode/issues/64837)
  reports loss on direct calls. In [2.6.6](https://github.com/anomalyco/opencode/blob/v2.6.6/packages/core/src/tool/mcp.ts#L137-L149),
  the tool builds a return value and content separately. Code Mode uses
  the [return value](https://github.com/anomalyco/opencode/blob/v2.6.6/packages/core/src/codemode/tool.ts#L1397-L1403)
  and [collects files separately](https://github.com/anomalyco/opencode/blob/v2.6.6/packages/core/src/codemode/tool.ts#L884-L903).
  This is consistent with the observed image plus JSON.
- [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector)
  can confirm a server's response. [OpenCoven's desktop-use work](https://github.com/OpenCoven/desktop-use/pull/51)
  also drives real clients with a deterministic endpoint. Our narrower
  experiment varies the result format and invocation path while keeping
  the same synthetic payload.

## Reproduction and data provenance

We ran [Codex CLI 0.179.0](https://github.com/openai/codex/releases/tag/rust-v0.179.0)
and [OpenCode 2.6.6](https://github.com/anomalyco/opencode/releases/tag/v2.6.6)
on macOS 26.7.3 arm64 with Python 3.12.14, Node.js 24.21.0 and npm 11.19.0.
Run from the repository root with Python 3.11 or later.

```sh
# Offline, no installation
python3 examples/verify.py
python3 -m mcp_output_probe inspect --fixture examples/compatibility.json

# Live, with npm access and permission to bind loopback
sh examples/reproduce.sh
```

The [script](reproduce.sh) creates a private directory under `captures/`,
sets an isolated home and installs `@openai/codex@0.179.0` and
`@opencode/cli@2.6.6`. It runs `compare --opencode-mode both`,
saves a JSON Lines ledger and matched requests, then verifies the ledger.
Success ends with `12/12 match the published matrix`. The CLI's marker
check alone cannot establish JSON completeness.

[compatibility.json](compatibility.json) contains the first run's
selected request items, client and mode, case, version, exit status and
receipt flags. The request URL is normalized. We removed host paths,
generated item IDs, unrelated input, prompt context and tool inventories.
The remaining call arguments and result blocks preserve their original
values. The receipt flags are recorded observations. To independently
confirm execution, repeat the live experiment.

### Replication note

During a separate packaging check, the verifier stopped at Codex
`mixed` before comparing content. Its original diagnostic grouped
the version, process exit and invocation checks. The temporary ledger
was discarded with the test directory, so we cannot identify which
check failed. We excluded that attempt from the results. A clean reinstall
reproduced all 12 cells. The verifier now names the failed field and
reports its expected and observed values. Keep the local `results.jsonl`
if a run fails.

## Limitations

- The sample is a tiny PNG, short English text and a flat JSON object.
  Large screenshots, token limits, truncation, remote resources, multiple
  images, errors and nested payloads may behave differently.
- Both clients use a custom local Responses provider. This isolates the
  client transformation. Hosted providers, desktop rendering, other
  transports and model interpretation are outside the measurement.
- These are pinned CLI builds and fixed programs. Neither the independent
  effect of the schema nor natural tool selection is identified.
- Only macOS arm64 was used for the live runs. Offline CI tests portability
  of the software and evidence. It does not repeat the client experiment.
