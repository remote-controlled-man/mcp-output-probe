# How the probe works

[Study](examples/compatibility.md) · [CLI reference](README.md#use-the-cli) · [Contributor checks](CONTRIBUTING.md)

## Measurement point

The probe observes the HTTP request that leaves the client after a tool
call. An MCP transport log stops at the server response. A model's answer
adds inference and selection effects. A scripted Responses endpoint lets
us inspect the intermediate representation while keeping the actual CLI in
the loop.

```mermaid
sequenceDiagram
    participant R as Trial runner
    participant C as Client CLI
    participant F as MCP fixture
    participant P as Local Responses endpoint
    R->>P: Bind a fresh loopback port
    R->>C: Start one client with a fixed prompt
    C->>F: Discover tool over stdio
    C->>P: Request with advertised tools
    P-->>C: Scripted direct call or execute program
    C->>F: Invoke read_probe
    F-->>C: Synthetic result and local receipt
    C->>P: Subsequent request with tool output
    Note over P: Capture the matched request here
    P-->>C: End the exchange
    R->>R: Check receipt and classify the observation
```

The sequence shows the relevant messages. Clients can send ancillary
requests. Each trial gets a new server, temporary directory and receipt.
The server remembers whether it ever requested a tool and retains the
last matching request. An ancillary request without tools cannot erase
the previous call. Trials run sequentially.

## Code map

| Module | Responsibility | Contract |
| --- | --- | --- |
| [fixture.py](mcp_output_probe/fixture.py) | Serve the deterministic stdio tool | Vary schema and JSON delivery. Keep caption, PNG and arguments fixed. Record actual invocation. |
| [live.py](mcp_output_probe/live.py) | Launch clients and script HTTP/SSE exchanges | Select a route, match the call ID and collect local evidence. Never execute arbitrary user-supplied JavaScript. |
| [responses_payload.py](mcp_output_probe/responses_payload.py) | Inspect captured requests offline | Pure transformations on parsed JSON. No subprocesses, sockets or filesystem access. |
| [cli.py](mcp_output_probe/cli.py) | Parse commands, enumerate trials and format results | Emit one JSON line per observation or trial. Keep unavailable cases visible. |
| [OpenCode plugin](mcp_output_probe/opencode_plugin/index.js) | Adapt two explicitly selected fixture routes | Preserve the typed return value. Recover the caption from the same call's metadata. |
| [verify.py](examples/verify.py) | Test the specific published claims | A separate reference table and exact payload checks. No imports from the probe. |

## Execution paths

One live trial is identified by client, client version, mode and fixture
case. `compare` runs the four cases in the same order for each path.
Selecting both OpenCode modes yields twelve trials and at most twelve
saved request files. Each client gets a 90-second timeout.

- **Codex direct.** An ephemeral read-only process uses a local provider
  and approval for the one fixture tool. The mock can address the known
  namespaced tool even if Codex defers advertising it. The fixture receipt
  is essential because a request containing a tool error can have the
  correct call ID.
- **OpenCode direct.** The server opts out of Code Mode and the run denies
  `execute`. The mock calls the advertised function.
- **OpenCode Code Mode.** The server uses OpenCode's default. The mock
  requires an advertised custom `execute` tool. Its only program returns
  `await tools.fixtureprobe.read_probe({})`. The outer call is a
  `custom_tool_call`, while both direct paths use `function_call`.

### Schema-bearing trials

The [second study](examples/typed.md) uses only `mixed` and `mirror-json`.
The fixture records the schema it advertised at `tools/list` and appends
one receipt with the actual result for each `tools/call`. The `typed`
ledger retains those receipts. The verifier requires exactly one per
trial and compares both sides of the exchange to independent expectations.

Codex Code Mode requests the advertised `exec` tool and emits the original
values separately. The preview control and treatment use a separate
executable. Only the treatment enables mixed direct output. OpenCode
loads the local plugin only for the two modes ending in `-plugin`.
The plugin has no cross-call cache. When the nested call finishes, its
caption travels with that call's metadata. The outer hook reads only
the matching single call in the fixed program. Neither client needs a
second MCP call. The provider records the request before responding.

## Observation and verification

| State | Interpretation |
| --- | --- |
| `blocked` | A client executable is absent or the endpoint cannot bind due to permissions. |
| `inconclusive` | The required request, scripted call, receipt or matching output is absent. Offline, no selected output matched. |
| `observed` | A matching output exists. Live trials also have a scripted call and a receipt. Some or all expected content can still be missing. |
| `error` | An offline input could not be read or parsed. |

The live ledger records client exit status separately. The study verifier
requires successful exits, a complete matrix, matching call and output
types, the expected route and exact content. The CLI is useful for
exploration across versions. The verifier deliberately rejects versions
or behaviors outside the frozen study.

## Classification

Both `function_call_output` and `custom_tool_call_output` can hold strings
or lists. The inspector joins `input_text` elements to find markers.
For an expected PNG it checks exact inline data URLs in `input_image`,
including the immediately following user message. The categories below
are evaluated in order.

| Label | With an expected PNG |
| --- | --- |
| `duplicate` | Multiple matching native or relocated copies |
| `native` | Matching image in the tool output |
| `relocated` | Matching image in the next user message |
| `base64-as-text` | Expected Base64 in tool text |
| `different-or-referenced` | An image is present in the tool output but the expected bytes cannot be confirmed |
| `missing` | None of these checks found the image |

Without a reference PNG, the CLI reports tool image references and
detects repeated references. It cannot prove byte identity. A text
marker can also match a substring. The study's stricter verifier decodes
image data, accepts a complete caption line and parses the JSON object.
Its rules are intentionally limited to this fixture.

## Keeping the experiment reproducible

The fixture and the reference data evolve together only after a reviewed
change to the research question. Keep evidence from separate client
versions distinguishable. When a new build changes the wire format, retain
the failed run privately, identify which layer changed and verify the
new behavior before updating an expectation. A previous revision can
always replay its own evidence offline.

Raw requests can contain prompts, paths and local instructions. Only the
reduced excerpts in [the study](examples/compatibility.json) belong in
version control. See [the contribution guide](CONTRIBUTING.md) for the
fields to preserve and the checks to run.
