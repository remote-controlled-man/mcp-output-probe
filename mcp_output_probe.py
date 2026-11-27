#!/usr/bin/env python3
"""Compare model-bound MCP output in Codex and OpenCode V2 on macOS/Linux.

Run `python3 mcp_output_probe.py inspect REQUEST.json` for an offline check,
or `python3 mcp_output_probe.py --self-test` for the socket-free tests.
Run `python3 mcp_output_probe.py` with both CLIs installed and a local listener
available. The probe uses a scripted Responses endpoint on 127.0.0.1 and a
synthetic MCP server. Use --mirror-json to also put the structured JSON in text,
or --without-json for a control with the same text and image and no structured JSON.
"""

import argparse
import base64
import errno
import gzip
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import zlib

from responses_payload import function_outputs, inspect_cli, inspect_output


SERVER = "fixtureprobe"
TOOL = "read_probe"
CALL_ID = "call_mcp_output_probe"
MODEL = "gpt-5.5"
PROMPT = "Use the fixtureprobe MCP tool to return its test image, then say OK."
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


def serve_fixture(case):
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
    if case != "without-json":
        result["structuredContent"] = STRUCTURED
        tool["outputSchema"] = schema
    if case == "mirror-json":
        result["content"].append({"type": "text", "text": json.dumps(STRUCTURED)})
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
        elif method == "tools/call" and request["params"]["name"] == TOOL:
            reply["result"] = result
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Unsupported fixture method"}
        print(json.dumps(reply), flush=True)


def inspect_request(body):
    for index, item in reversed(function_outputs(body)):
        if item["call_id"] == CALL_ID:
            return inspect_output(body, index, **EXPECTATIONS)
    return None


def advertised_tool(tools, namespace=None):
    for tool in tools:
        if tool.get("type") == "namespace":
            found = advertised_tool(tool.get("tools", []), tool.get("name"))
            if found:
                return found
        if tool.get("type") == "function":
            name = tool.get("name", "")
            if name in (f"{SERVER}_{TOOL}", f"mcp__{SERVER}__{TOOL}") or (
                name == TOOL and (namespace or tool.get("namespace")) in (SERVER, f"mcp__{SERVER}")
            ):
                return name, namespace or tool.get("namespace")
    return None


def response_events(model, number, tool=None):
    response = {"id": f"resp_probe_{number}", "object": "response", "created_at": 0,
                "model": model, "status": "in_progress", "output": []}
    events = [{"type": "response.created", "response": response}]
    if tool:
        name, namespace = tool
        item = {"type": "function_call", "id": "fc_probe", "call_id": CALL_ID,
                "name": name, "arguments": "{}", "status": "completed"}
        if namespace:
            item["namespace"] = namespace
        events.extend([
            {"type": "response.output_item.added", "output_index": 0,
             "item": {**item, "arguments": "", "status": "in_progress"}},
            {"type": "response.function_call_arguments.delta", "item_id": item["id"],
             "output_index": 0, "delta": "{}"},
            {"type": "response.function_call_arguments.done", "item_id": item["id"],
             "output_index": 0, "arguments": "{}", "name": name},
        ])
    else:
        text = {"type": "output_text", "text": "OK", "annotations": []}
        item = {"type": "message", "id": "msg_probe", "role": "assistant", "status": "completed",
                "content": [text]}
        events.extend([
            {"type": "response.output_item.added", "output_index": 0,
             "item": {**item, "content": [], "status": "in_progress"}},
            {"type": "response.output_text.delta", "item_id": item["id"], "output_index": 0,
             "content_index": 0, "delta": "OK"},
        ])
    events.append({"type": "response.output_item.done", "output_index": 0, "item": item})
    usage = {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
             "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}
    events.append({"type": "response.completed", "response": {**response, "status": "completed",
                   "output": [item], "usage": usage}})
    return "".join(f"event: {event['type']}\ndata: {json.dumps({**event, 'sequence_number': index})}\n\n"
                   for index, event in enumerate(events)).encode("utf-8")


class Provider(http.server.BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *_args):
        pass

    def reply(self, content_type, data):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/v1/models":
            self.send_error(404)
            return
        self.reply("application/json", json.dumps({"object": "list", "data": [
            {"id": MODEL, "object": "model", "owned_by": "fixture"}]}).encode())

    def do_POST(self):
        if self.path.split("?", 1)[0] not in ("/v1/responses", "/responses"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 8 * 1024 * 1024:
                self.send_error(413)
                return
            raw = self.rfile.read(length)
            if self.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Responses request must be an object")
        except (OSError, ValueError, EOFError):
            self.send_error(400)
            return
        self.server.requests += 1
        tool = None
        verdict = inspect_request(body)
        if verdict is not None:
            self.server.verdict = verdict
            self.server.observed_request = body
        elif PROMPT in json.dumps(body.get("input")):
            tool = advertised_tool(body.get("tools", []))
            if not tool and self.server.client == "codex":
                # Codex may defer advertising MCP tools while retaining their routes.
                tool = (TOOL, f"mcp__{SERVER}")
            self.server.tool_offered = tool is not None
        wire = response_events(body.get("model", MODEL), self.server.requests, tool)
        self.reply("text/event-stream", wire)


def child_launch(client, binary, root, base_url, case):
    allowed = ("PATH", "HOME", "LOGNAME", "USER", "TMPDIR", "TERM", "LANG", "LC_ALL",
               "CODEX_SANDBOX_NETWORK_DISABLED")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    fixture = [sys.executable, str(Path(__file__).resolve()), "--fixture"]
    if case != "mixed":
        fixture.append(f"--{case}")
    env["NO_PROXY"] = "127.0.0.1"
    if client == "codex":
        settings = {
            "cli_auth_credentials_store": "ephemeral", "analytics.enabled": False,
            "check_for_update_on_startup": False, "features.apps": False, "features.plugins": False,
            "features.hooks": False, "model_provider": "fixture", "approval_policy": "never",
            "sqlite_home": str(root), "log_dir": str(root), "model_providers.fixture.name": "Fixture",
            "model_providers.fixture.base_url": base_url, "model_providers.fixture.wire_api": "responses",
            "model_providers.fixture.requires_openai_auth": False,
            "model_providers.fixture.supports_websockets": False,
            f"mcp_servers.{SERVER}.command": fixture[0], f"mcp_servers.{SERVER}.args": fixture[1:],
            f"mcp_servers.{SERVER}.required": True,
        }
        args = [binary, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--model", MODEL]
        for key, value in settings.items():
            args.extend(["-c", f"{key}={json.dumps(value)}"])
        return [*args, PROMPT], env

    for kind in ("config", "data", "cache", "state"):
        path = root / kind
        path.mkdir()
        env[f"XDG_{kind.upper()}_HOME"] = str(path)
    env.update({"OPENAI_API_KEY": "sk-local-fixture-only", "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_CLAUDE_CODE": "1"})
    config = {"providers": {"openai": {"settings": {"baseURL": base_url, "transport": "http",
                                                     "encoding": "none"}}},
              "mcp": {"servers": {SERVER: {"type": "local", "command": fixture, "codemode": False}}},
              "permissions": [{"action": "execute", "resource": "*", "effect": "deny"},
                              {"action": f"{SERVER}_{TOOL}", "resource": "*", "effect": "allow"}]}
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    return [binary, "run", "--standalone", "--model", f"openai/{MODEL}", PROMPT], env


def run_client(client, binary, case, capture_dir):
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as mock, tempfile.TemporaryDirectory() as directory:
        mock.client, mock.requests, mock.tool_offered, mock.verdict = client, 0, False, None
        mock.observed_request = None
        root = Path(directory)
        base_url = f"http://127.0.0.1:{mock.server_port}/v1"
        args, env = child_launch(client, binary, root, base_url, case)
        thread = threading.Thread(target=mock.serve_forever, daemon=True)
        thread.start()
        try:
            with (root / "client.log").open("wb") as log:
                with subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=log, start_new_session=True) as process:
                    try:
                        status = process.wait(timeout=90)
                    except subprocess.TimeoutExpired:
                        status = "timeout"
                    finally:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
        finally:
            mock.shutdown()
            thread.join()
        verdict = {"client": client, "fixture_case": case, "client_exit": status, "local_requests": mock.requests,
                   "scripted_tool_call": mock.tool_offered, "result": mock.verdict}
        if mock.verdict is None:
            verdict["status"] = "inconclusive"
            verdict["client_log_tail"] = (root / "client.log").read_text(errors="replace")[-1200:]
        else:
            verdict["status"] = "observed"
            if capture_dir is not None:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=capture_dir,
                                                 prefix=f"{client}-{case}-", suffix=".json", delete=False) as capture:
                    json.dump(mock.observed_request, capture, indent=2)
                    capture.write("\n")
                    verdict["request_file"] = capture.name
        return verdict


def self_test():
    from types import SimpleNamespace

    class InMemoryHandler(Provider):
        def setup(self):
            self.rfile = io.BytesIO(self.request)
            self.wfile = output

        def finish(self):
            pass

    mock = SimpleNamespace(client="codex", requests=0, tool_offered=False, verdict=None)

    def post(body):
        nonlocal output
        output = io.BytesIO()
        data = json.dumps(body).encode()
        raw = b"POST /v1/responses HTTP/1.0\r\nContent-Length: %d\r\n\r\n" % len(data) + data
        InMemoryHandler(raw, ("127.0.0.1", 0), mock)
        response = output.getvalue()
        assert response.startswith(b"HTTP/1.0 200 "), response[:150]
        return [json.loads(line[6:]) for line in response.splitlines() if line.startswith(b"data: ")]

    output = None
    first = {"model": MODEL, "input": [{"role": "user", "content": PROMPT}], "tools": [
        {"type": "namespace", "name": f"mcp__{SERVER}", "tools": [{"type": "function", "name": TOOL}]}]}
    events = post(first)
    assert mock.verdict is None and mock.tool_offered
    assert events[-1]["response"]["output"][0]["call_id"] == CALL_ID
    assert events[-1]["response"]["output"][0]["namespace"] == f"mcp__{SERVER}"

    text = {"type": "input_text", "text": MARKER}
    image = {"type": "input_image", "image_url": DATA_URL}
    json_text = {"type": "input_text", "text": json.dumps(STRUCTURED)}
    cases = [("native", [text, image], [], False),
             ("native", [text, image, json_text], [], True),
             ("missing", [text], [], False),
             ("base64-as-text", json.dumps([text, image]), [], False),
             ("duplicate", [text, image, image], [], False),
             ("relocated", [text], [{"role": "user", "content": [image]}], False)]
    for expected, payload, extra, json_visible in cases:
        reply = {"type": "function_call_output", "call_id": CALL_ID, "output": payload}
        events = post({"model": MODEL, "input": [reply, *extra]})
        assert mock.verdict["image"] == expected and mock.verdict["text"], mock.verdict
        assert mock.verdict["json_marker_visible"] == json_visible, mock.verdict
        assert events[-1]["response"]["output"][0]["type"] == "message"
    post({"model": MODEL, "input": [{"type": "function_call_output", "call_id": CALL_ID,
                                     "output": json.dumps(STRUCTURED)}]})
    assert mock.verdict == {"image": "missing", "exact_png_count": 0, "text": False,
                            "json_marker_visible": True}
    assert inspect_request({"input": [{"type": "function_call_output", "call_id": "other"}]}) is None
    print(f"PASS: fake Responses HTTP/SSE exchange and {len(cases) + 1} payload cases")


def main():
    if sys.argv[1:2] == ["inspect"]:
        return inspect_cli(sys.argv[2:], {**EXPECTATIONS, "call_id": CALL_ID})
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    controls = parser.add_mutually_exclusive_group()
    controls.add_argument("--mirror-json", action="store_const", dest="case", const="mirror-json")
    controls.add_argument("--without-json", action="store_const", dest="case", const="without-json")
    parser.add_argument("--client", choices=("both", "codex", "opencode"), default="both")
    parser.add_argument("--capture-dir", type=Path, help="Save matched request JSON files to this directory")
    parser.set_defaults(case="mixed")
    args = parser.parse_args()
    if args.fixture:
        serve_fixture(args.case)
        return 0
    if args.self_test:
        self_test()
        return 0

    try:
        with http.server.HTTPServer(("127.0.0.1", 0), Provider):
            pass
    except OSError as error:
        if error.errno in (errno.EPERM, errno.EACCES):
            print("Blocked: this runtime cannot start a local test endpoint on 127.0.0.1.", file=sys.stderr)
            return 2
        raise
    if args.capture_dir is not None:
        args.capture_dir.mkdir(parents=True, exist_ok=True)
    success = True
    clients = ("codex", "opencode") if args.client == "both" else (args.client,)
    for client in clients:
        binary = shutil.which(client)
        if binary is None:
            print(json.dumps({"client": client, "status": "blocked", "reason": "executable not installed"}))
            success = False
            continue
        result = run_client(client, binary, args.case, args.capture_dir)
        print(json.dumps(result))
        success = success and result["result"] is not None
    return 0 if success else 2


if __name__ == "__main__":
    sys.exit(main())
