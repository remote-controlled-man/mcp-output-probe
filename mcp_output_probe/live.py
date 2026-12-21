"""Run the two clients against a scripted local Responses endpoint."""

import gzip
import http.server
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading

from .fixture import CALL_ID, DATA_URL, EXPECTATIONS, MARKER, SERVER, STRUCTURED, TOOL
from .responses_payload import inspect_output, tool_outputs


MODEL = "gpt-5.5"
PROMPT = "Use the fixtureprobe MCP tool to return its test image, then say OK."
FIXTURE_RECEIPT = "fixture-called"
CODE_INPUT = f"return await tools.{SERVER}.{TOOL}({{}})"
CODEX_INPUT = f"""const r = await tools.mcp__{SERVER}__{TOOL}({{}})
text(r.content[0].text)
image(r.content[1])
text(r.structuredContent)"""


def inspect_request(body):
    for index, item in reversed(tool_outputs(body)):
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
    if tool in (("execute", None), ("exec", None)):
        program = CODEX_INPUT if tool[0] == "exec" else CODE_INPUT
        item = {"type": "custom_tool_call", "id": "ctc_probe", "call_id": CALL_ID,
                "name": tool[0], "input": program, "status": "completed"}
        events.extend([
            {"type": "response.output_item.added", "output_index": 0,
             "item": {**item, "input": "", "status": "in_progress"}},
            {"type": "response.custom_tool_call_input.delta", "item_id": item["id"],
             "output_index": 0, "delta": program},
            {"type": "response.custom_tool_call_input.done", "item_id": item["id"],
             "output_index": 0, "input": program},
        ])
    elif tool:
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
            tools = body.get("tools", [])
            if self.server.mode in ("code", "code-plugin"):
                name = "exec" if self.server.client == "codex" else "execute"
                if any(t.get("type") == "custom" and t.get("name") == name for t in tools):
                    tool = (name, None)
            else:
                tool = advertised_tool(tools)
                if not tool and self.server.client == "codex":
                    # Codex may defer advertising MCP tools while retaining their routes.
                    tool = (TOOL, f"mcp__{SERVER}")
            if tool is not None:
                self.server.tool_offered = True
        wire = response_events(body.get("model", MODEL), self.server.requests, tool)
        self.reply("text/event-stream", wire)


def child_launch(client, binary, root, base_url, case, *, mode="direct"):
    allowed = ("PATH", "HOME", "LOGNAME", "USER", "TMPDIR", "TERM", "LANG", "LC_ALL",
               "CODEX_SANDBOX_NETWORK_DISABLED")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    fixture = [sys.executable, "-I", str(Path(__file__).with_name("fixture.py").resolve()), case,
               str(root / FIXTURE_RECEIPT)]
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
            f"mcp_servers.{SERVER}.tools.{TOOL}.approval_mode": "approve",
        }
        args = [binary, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--model", MODEL]
        if mode == "code":
            args.extend(["--enable", "code_mode"])
        elif mode == "mixed-output":
            args.extend(["--enable", "mcp_direct_call_mixed_output"])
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
              "mcp": {"servers": {SERVER: {"type": "local", "command": fixture}}},
              "permissions": [{"action": f"{SERVER}_{TOOL}", "resource": "*", "effect": "allow"}]}
    if mode in ("direct", "direct-plugin"):
        config["mcp"]["servers"][SERVER]["codemode"] = False
        config["permissions"].append({"action": "execute", "resource": "*", "effect": "deny"})
    if mode in ("direct-plugin", "code-plugin"):
        config["plugins"] = [str(Path(__file__).with_name("opencode_plugin").resolve())]
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    return [binary, "run", "--standalone", "--model", f"openai/{MODEL}", PROMPT], env


def missing_observation(requests, tool_offered, fixture_called, captured):
    if not requests:
        return "no request reached the mock endpoint"
    if not tool_offered:
        return "the mock did not ask for the fixture tool"
    if not fixture_called:
        return "the fixture tool was not invoked"
    if not captured:
        return "the fixture ran but no matching tool result reached the mock endpoint"
    return None


def client_version(binary):
    try:
        result = subprocess.run([binary, "--version"], check=True, capture_output=True,
                                text=True, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"{Path(binary).name} --version failed ({type(error).__name__})", file=sys.stderr)
        return None
    lines = result.stdout.strip().splitlines()
    if not lines:
        print(f"{Path(binary).name} --version returned empty stdout", file=sys.stderr)
    return lines[0] if lines else None


def run_client(client, binary, case, capture_dir, *, mode="direct"):
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as mock, tempfile.TemporaryDirectory() as directory:
        mock.client, mock.requests, mock.tool_offered, mock.verdict = client, 0, False, None
        mock.mode = mode
        mock.observed_request = None
        root = Path(directory)
        base_url = f"http://127.0.0.1:{mock.server_port}/v1"
        args, env = child_launch(client, binary, root, base_url, case, mode=mode)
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
        receipt = root / FIXTURE_RECEIPT
        try:
            calls = [json.loads(line) for line in receipt.read_text(encoding="utf-8").splitlines()]
        except (OSError, ValueError):
            calls = []
        fixture_called = bool(calls)
        reason = missing_observation(mock.requests, mock.tool_offered, fixture_called, mock.verdict is not None)
        verdict = {"client": client, "fixture_case": case, "client_exit": status, "local_requests": mock.requests,
                   "scripted_tool_call": mock.tool_offered, "fixture_called": fixture_called, "fixture_calls": calls,
                   "result": mock.verdict if reason is None else None}
        if reason:
            verdict["status"] = "inconclusive"
            verdict["reason"] = reason
            verdict["client_log_tail"] = (root / "client.log").read_text(errors="replace")[-1200:]
        else:
            verdict["status"] = "observed"
            if capture_dir is not None:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=capture_dir,
                                                 prefix=f"{client}-{mode}-{case}-", suffix=".json", delete=False) as capture:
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

    mock = SimpleNamespace(client="codex", mode="direct", requests=0, tool_offered=False, verdict=None)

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

    # OpenCode may send a second request with the same prompt but no tools.
    mock.client, mock.tool_offered = "opencode", False
    post({**first, "tools": [{"type": "function", "name": f"{SERVER}_{TOOL}"}]})
    assert mock.tool_offered
    events = post({"input": first["input"]})
    assert events[-1]["response"]["output"][0]["type"] == "message"
    assert mock.tool_offered

    mock.mode, mock.tool_offered = "code", False
    events = post(first)
    assert not mock.tool_offered, "Code Mode must never fall back to a direct call"
    events = post({**first, "tools": [{"type": "custom", "name": "execute"}]})
    call = events[-1]["response"]["output"][0]
    assert mock.tool_offered and call["type"] == "custom_tool_call" and call["name"] == "execute"
    assert call["input"] == "return await tools.fixtureprobe.read_probe({})"
    custom = {"type": "custom_tool_call_output", "call_id": CALL_ID,
              "output": [{"type": "input_text", "text": json.dumps(STRUCTURED)},
                         {"type": "input_image", "image_url": DATA_URL}]}
    events = post({"input": [*first["input"], call, custom]})
    assert mock.verdict == {"image": "native", "exact_png_count": 1, "text": False,
                            "json_marker_visible": True}
    assert events[-1]["response"]["output"][0]["type"] == "message"
    mock.client, mock.mode, mock.tool_offered = "codex", "code", False
    events = post(first)
    assert not mock.tool_offered, "Codex exec must not fall back to a direct call"
    events = post({**first, "tools": [{"type": "custom", "name": "exec"}]})
    call = events[-1]["response"]["output"][0]
    assert mock.tool_offered and call["type"] == "custom_tool_call" and call["name"] == "exec"
    assert call["input"].splitlines() == [
        "const r = await tools.mcp__fixtureprobe__read_probe({})",
        "text(r.content[0].text)", "image(r.content[1])", "text(r.structuredContent)"]
    assert events[2]["delta"] == events[3]["input"] == call["input"]
    mock.mode = "direct"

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
