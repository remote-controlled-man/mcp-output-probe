"""Synthetic stdio MCP server and its sample output."""

import base64
import json
from pathlib import Path
import struct
import sys
import zlib


SERVER = "fixtureprobe"
TOOL = "read_probe"
CALL_ID = "call_mcp_output_probe"
MARKER = "mcp-output-probe-text"
STRUCTURED = {"width": 1, "height": 1, "marker": "mcp-output-probe-json"}


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (b"\x89PNG\r\n\x1a\n"
       + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
       + png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
       + png_chunk(b"IEND", b""))
B64 = base64.b64encode(PNG).decode("ascii")
DATA_URL = f"data:image/png;base64,{B64}"
EXPECTATIONS = {"png_url": DATA_URL, "text_marker": MARKER, "json_marker": STRUCTURED["marker"]}


def serve_fixture(case, call_receipt=None):
    result = {
        "content": [{"type": "text", "text": MARKER},
                    {"type": "image", "mimeType": "image/png", "data": B64}],
        "isError": False,
    }
    schema = {"type": "object", "properties": {"width": {"type": "integer"},
              "height": {"type": "integer"}, "marker": {"type": "string"}},
              "required": list(STRUCTURED)}
    tool = {"name": TOOL, "description": "Return a test PNG and marker.",
            "inputSchema": {"type": "object", "properties": {}}}
    if case in ("mixed", "mirror-json"):
        result["structuredContent"] = STRUCTURED
        tool["outputSchema"] = schema
    if case in ("mirror-json", "text-json"):
        result["content"].append({"type": "text", "text": json.dumps(STRUCTURED)})
    listed_schema = None
    for raw in sys.stdin:
        request = json.loads(raw)
        if "id" not in request:
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        method = request["method"]
        if method == "initialize":
            reply["result"] = {"protocolVersion": request["params"]["protocolVersion"],
                               "capabilities": {"tools": {}},
                               "serverInfo": {"name": SERVER, "version": "0.1.0"}}
        elif method == "tools/list":
            reply["result"] = {"tools": [tool]}
            listed_schema = tool.get("outputSchema")
        elif method == "tools/call" and request["params"]["name"] == TOOL:
            reply["result"] = result
            if call_receipt is not None:
                try:
                    with call_receipt.open("a", encoding="utf-8") as log:
                        print(json.dumps({"outputSchema": listed_schema, "result": result}), file=log)
                except OSError as error:
                    raise SystemExit(f"Could not record fixture invocation: {error.strerror}") from error
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Unsupported fixture method"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    serve_fixture(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else None)
