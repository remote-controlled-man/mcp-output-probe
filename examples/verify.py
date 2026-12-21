"""Check reduced evidence or a trusted local comparison against the published table."""

import argparse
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
TYPED_TABLE = {
    ("codex", "direct"):           ("J",   "J"),
    ("codex", "code"):             ("TPJ", "TPJ"),
    ("opencode", "direct"):        ("TP",  "TPJ"),
    ("opencode", "direct-plugin"): ("TPJ", "TPJ"),
    ("opencode", "code"):          ("PJ",  "PJ"),
    ("opencode", "code-plugin"):   ("TPJ", "TPJ"),
    ("codex", "preview-direct"):   ("J",   "J"),
    ("codex", "mixed-output"):     ("TPJ", "TPJ"),
}
PREVIEW_MODES = ("preview-direct", "mixed-output")
PROGRAMS = {
    "codex": ("exec", """const r = await tools.mcp__fixtureprobe__read_probe({})
text(r.content[0].text)
image(r.content[1])
text(r.structuredContent)"""),
    "opencode": ("execute", "return await tools.fixtureprobe.read_probe({})"),
}


def parse_json(data):
    def unique_keys(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    return json.loads(data, object_pairs_hook=unique_keys)


def check_fixture(row, label):
    schema = {"type": "object", "properties": {"width": {"type": "integer"}, "height": {"type": "integer"},
              "marker": {"type": "string"}}, "required": ["width", "height", "marker"]}
    content = [{"type": "text", "text": TEXT},
               {"type": "image", "mimeType": "image/png", "data": base64.b64encode(PNG).decode("ascii")}]
    if row["fixture_case"] == "mirror-json":
        content.append({"type": "text", "text": json.dumps(OBJECT)})
    expected = [{"outputSchema": schema, "result": {"isError": False, "content": content,
                                                    "structuredContent": OBJECT}}]
    if json.dumps(row.get("fixture_calls"), sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{label}: expected one call with the original schema and result")


def measure(body, client, mode):
    call, reply = [i for i in body["input"] if i.get("call_id") == "call_mcp_output_probe"]
    scripted = mode in ("code", "code-plugin")
    kind = "custom_tool_call" if scripted else "function_call"
    if body["model"] != "gpt-5.5" or call["type"] != kind or reply["type"] != kind + "_output":
        raise ValueError("wrong model or call pair")
    if scripted:
        if (call["name"], call["input"]) != PROGRAMS[client]:
            raise ValueError("unexpected Code Mode program")
    else:
        name = "read_probe" if client == "codex" else "fixtureprobe_read_probe"
        if call["name"] != name or parse_json(call["arguments"]) != {}:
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
            if client == "codex" and scripted:
                text = re.sub(r"^Script completed\nWall time [0-9.]+ seconds\nOutput:\n?", "", text)
            elif client == "codex":
                text = re.sub(r"^Wall time: [0-9.]+ seconds\nOutput:\n?", "", text)
            for line in text.splitlines():
                if line == TEXT:
                    found.append("T")
                elif json.dumps(parse_json(line), sort_keys=True) == json.dumps(OBJECT, sort_keys=True):
                    found.append("J")
                else:
                    raise ValueError("JSON fields changed")
        else:
            raise ValueError("unexpected content block")
    if len(set(found)) != len(found):
        raise ValueError("repeated content")
    return "".join(k for k in "TPJ" if k in found)


def verify(path, *, typed=False, stable_only=False):
    live = path.suffix == ".jsonl"
    data = path.read_text(encoding="utf-8")
    rows = [parse_json(line) for line in data.splitlines()] if live else parse_json(data)["interactions"]
    table = TYPED_TABLE if typed else TABLE
    if stable_only:
        table = {key: results for key, results in table.items() if key[1] not in PREVIEW_MODES}
    cases = ("mixed", "mirror-json") if typed else CASES
    remaining = {(c, m, case): result for (c, m), results in table.items()
                 for case, result in zip(cases, results, strict=True)}
    total = len(remaining)
    for row in rows:
        client, mode, case = row["client"], row["mode"], row["fixture_case"]
        label = f"{client} / {mode} / {case}"
        expected = remaining.pop((client, mode, case), None)
        if expected is None:
            raise ValueError(f"{label}: duplicate or unknown cell")
        version = "codex-cli 0.180.0-alpha.13" if mode in PREVIEW_MODES else VERSIONS[client]
        required = {"client_version": version, "client_exit": 0, "status": "observed",
                    "fixture_called": True, "scripted_tool_call": True}
        for field, value in required.items():
            actual = row.get(field)
            if type(actual) is not type(value) or actual != value:
                raise ValueError(f"{label}: {field} expected {value!r}, got {actual!r}")
        if typed:
            check_fixture(row, label)
        body = parse_json(Path(row["request_file"]).read_text(encoding="utf-8")) if live else row["request"]["body"]
        result = measure(body, client, mode)
        if result != expected:
            raise ValueError(f"{label}: expected {expected}, got {result or 'empty'}")
        print(f"{label:<38} {result}")
    if remaining:
        raise ValueError(f"missing cells: {list(remaining)}")
    print(f"{total}/{total} match the published matrix (T text, P PNG, J JSON).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--typed", action="store_true", help="Check the 16 schema-bearing client trials")
    parser.add_argument("--stable-only", action="store_true", help="Require exactly the 12 stable typed trials")
    parser.add_argument("path", type=Path, nargs="?", help="Reduced JSON or trusted local JSONL ledger")
    args = parser.parse_args()
    if args.stable_only and not (args.typed and args.path):
        parser.error("--stable-only requires --typed and a stable-only ledger")
    default = "typed.json" if args.typed else "compatibility.json"
    try:
        verify(args.path or Path(__file__).with_name(default), typed=args.typed, stable_only=args.stable_only)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        sys.exit(f"FAIL: {error}")
