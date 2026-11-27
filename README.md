# MCP Output Probe

Check which parts of an MCP tool result reached the request sent to a model.
The probe focuses on text, inline PNGs, and markers from `structuredContent`
in OpenAI Responses requests.

## Inspect an existing request

Python 3.9 or newer is sufficient. Pass a Responses request JSON file or an
OpenCode HTTP recording with `interactions`.

```sh
python3 mcp_output_probe.py inspect request.json
python3 mcp_output_probe.py inspect request.json --call-id call_123 \
  --png expected.png --text-marker screenshot-ready --json-marker record-123
```

The command prints one JSON line per observed tool output. An `inconclusive`
row means the selected tool output was absent from the capture. `missing`
means the tool output was observed but it contained no matching image.
With `--png`, the probe can recognize the expected image when a client puts
it in the next user message or leaves its Base64 in text. An image URL or
file reference with unverified bytes is reported as `different-or-referenced`.

A JSON marker is a presence check for a known value in the visible tool
text. It does not validate an entire JSON object.

## Compare Codex and OpenCode V2

Install the two CLIs and run on macOS or Linux with loopback networking.
The probe serves a synthetic MCP result over stdio and sends a scripted
Responses stream over `127.0.0.1`. It uses a temporary working directory and
a dummy credential for the local provider. No real model is needed.

```sh
python3 mcp_output_probe.py --capture-dir captures
python3 mcp_output_probe.py --without-json --capture-dir captures
python3 mcp_output_probe.py --mirror-json --capture-dir captures
python3 mcp_output_probe.py inspect --fixture captures/*.json
```

Use `--without-json` to keep the same text and PNG while removing
`structuredContent`. Use `--mirror-json` to retain `structuredContent` and
also write its JSON into a text block. `--client codex` or `--client opencode`
runs one client. The launchers exercise direct MCP calls on the Responses
route. Live capture on both unmodified CLIs remains unverified.

The exit status is `0` when all requested inputs produced an observation,
even if a tool result lost content. Status `2` indicates an error, a blocked
run, or a missing observation.

## Verify offline

```sh
python3 mcp_output_probe.py --self-test
```
