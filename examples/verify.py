"""Check reduced evidence or a trusted local comparison against the published table."""

import base64
import json
from pathlib import Path
import re
import sys


# Keep this reference independent of the CLI classifier and fixture generator.
TEXT = "mcp-output-probe-text"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
OBJECT = {"width": 1, "height": 1, "marker": "mcp-output-probe-json"}
VERSIONS = {"codex": "codex-cli 0.179.0", "opencode": "opencode v2.6.6"}
CASES = ("mixed", "without-json", "mirror-json", "text-json")
# T = original text, P = exact native PNG, J = complete JSON object.
TABLE = {
    ("codex", "direct"):   ("J",  "TP", "J",   "TPJ"),
    ("opencode", "direct"): ("TP", "TP", "TPJ", "TPJ"),
    ("opencode", "code"):   ("PJ", "TP", "PJ",  "TPJ"),
}


def measure(body, client, mode):
    call, reply = [i for i in body["input"] if i.get("call_id") == "call_mcp_output_probe"]
    kind = "custom_tool_call" if mode == "code" else "function_call"
    if body["model"] != "gpt-5.5" or call["type"] != kind or reply["type"] != kind + "_output":
        raise ValueError("wrong model or call pair")
    if mode == "code":
        if call["name"] != "execute" or call["input"] != "return await tools.fixtureprobe.read_probe({})":
            raise ValueError("unexpected Code Mode program")
    else:
        name = "read_probe" if client == "codex" else "fixtureprobe_read_probe"
        if call["name"] != name or json.loads(call["arguments"]) != {}:
            raise ValueError("unexpected direct call")
        if client == "codex" and call.get("namespace") != "mcp__fixtureprobe":
            raise ValueError("wrong MCP namespace")

    parts = reply["output"]
    if isinstance(parts, str):
        parts = [{"type": "input_text", "text": parts}]
    found = []
    for part in parts:
        if part["type"] == "input_image":
            mime, data = part["image_url"].split(",", 1)
            if mime != "data:image/png;base64" or base64.b64decode(data, validate=True) != PNG:
                raise ValueError("PNG bytes changed")
            found.append("P")
        elif part["type"] == "input_text":
            text = part["text"]
            if client == "codex":
                text = re.sub(r"^Wall time: [0-9.]+ seconds\nOutput:\n?", "", text)
            for line in text.splitlines():
                if line == TEXT:
                    found.append("T")
                elif json.dumps(json.loads(line), sort_keys=True) == json.dumps(OBJECT, sort_keys=True):
                    found.append("J")
                else:
                    raise ValueError("JSON fields changed")
        else:
            raise ValueError("unexpected content block")
    if len(set(found)) != len(found):
        raise ValueError("repeated content")
    return "".join(k for k in "TPJ" if k in found)


def verify(path):
    live = path.suffix == ".jsonl"
    data = path.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in data.splitlines()] if live else json.loads(data)["interactions"]
    remaining = {(c, m, case): result for (c, m), results in TABLE.items()
                 for case, result in zip(CASES, results, strict=True)}
    total = len(remaining)
    for row in rows:
        client, mode, case = row["client"], row["mode"], row["fixture_case"]
        label = f"{client} / {mode} / {case}"
        expected = remaining.pop((client, mode, case), None)
        if expected is None:
            raise ValueError(f"{label}: duplicate or unknown cell")
        required = {"client_version": VERSIONS[client], "client_exit": 0, "status": "observed",
                    "fixture_called": True, "scripted_tool_call": True}
        for field, value in required.items():
            actual = row.get(field)
            if type(actual) is not type(value) or actual != value:
                raise ValueError(f"{label}: {field} expected {value!r}, got {actual!r}")
        body = json.loads(Path(row["request_file"]).read_text(encoding="utf-8")) if live else row["request"]["body"]
        result = measure(body, client, mode)
        if result != expected:
            raise ValueError(f"{label}: expected {expected}, got {result or 'empty'}")
        print(f"{label:<38} {result}")
    if remaining:
        raise ValueError(f"missing cells: {list(remaining)}")
    print(f"{total}/{total} match the published matrix (T text, P PNG, J JSON).")


if __name__ == "__main__":
    try:
        verify(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("compatibility.json"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        sys.exit(f"FAIL: {error}")
