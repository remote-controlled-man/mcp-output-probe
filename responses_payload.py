"""Inspect tool outputs in captured Responses requests."""

import argparse
import base64
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


IMAGE_DATA_IN_TEXT = re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/]{24,}")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def image_references(parts):
    if not isinstance(parts, list):
        return []
    references = []
    for part in parts:
        if isinstance(part, dict) and part.get("type") == "input_image":
            value = part.get("image_url") or part.get("file_id")
            if isinstance(value, str) and value:
                references.append(value)
    return references


def model_text(output):
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return "\n".join(part["text"] for part in output if isinstance(part, dict)
                         and part.get("type") == "input_text" and isinstance(part.get("text"), str))
    return ""


def function_outputs(body):
    items = body.get("input")
    if not isinstance(items, list):
        return []
    return [(index, item) for index, item in enumerate(items)
            if isinstance(item, dict) and item.get("type") == "function_call_output"
            and isinstance(item.get("call_id"), str) and item["call_id"]
            and isinstance(item.get("output"), (str, list))]


def inspect_output(body, index, *, png_url=None, text_marker=None, json_marker=None):
    items = body["input"]
    output = items[index]["output"]
    text = model_text(output)
    native = image_references(output)
    relocated = 0
    as_text = bool(IMAGE_DATA_IN_TEXT.search(text))
    if png_url:
        following = items[index + 1] if index + 1 < len(items) else None
        if isinstance(following, dict) and following.get("role") == "user":
            relocated = image_references(following.get("content")).count(png_url)
        native_count = native.count(png_url)
        as_text = png_url.split(",", 1)[1] in text
        duplicate = native_count + relocated > 1
    else:
        native_count = len(native)
        duplicate = native_count > len(set(native))

    image = "missing"
    if duplicate:
        image = "duplicate"
    elif native_count:
        image = "native"
    elif relocated:
        image = "relocated"
    elif as_text:
        image = "base64-as-text"
    elif native:
        image = "different-or-referenced"

    verdict = {"image": image}
    if png_url:
        verdict["exact_png_count"] = native_count + relocated
    else:
        verdict["tool_image_count"] = native_count
    if text_marker is not None:
        verdict["text"] = text_marker in text
    if json_marker is not None:
        verdict["json_marker_visible"] = json_marker in text
    return verdict


def request_bodies(document):
    if not isinstance(document, dict):
        raise ValueError("expected a Responses request object or recording object")
    if "input" in document:
        yield document
        return
    interactions = document.get("interactions")
    if not isinstance(interactions, list):
        raise ValueError("expected a request with input, or a recording with interactions")
    for interaction in interactions:
        request = interaction.get("request", {}) if isinstance(interaction, dict) else {}
        if not isinstance(request, dict):
            continue
        url = request.get("url", "")
        if not isinstance(url, str) or not urlsplit(url).path.rstrip("/").endswith("/responses"):
            continue
        body = request.get("body")
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, dict) or "input" not in body:
            raise ValueError("recording contains a Responses request with an invalid body")
        yield body


def inspect_document(document, source, *, call_id=None, **expectations):
    rows = []
    for request, body in enumerate(request_bodies(document), 1):
        for index, output in function_outputs(body):
            if call_id is not None and output["call_id"] != call_id:
                continue
            verdict = inspect_output(body, index, **expectations)
            rows.append({"source": source, "status": "observed", "request": request,
                         "call_id": output["call_id"], **verdict})
    if not rows:
        rows.append({"source": source, "status": "inconclusive", "reason": "no matching tool output"})
    return rows


def inspect_cli(argv, fixture):
    parser = argparse.ArgumentParser(prog="mcp_output_probe.py inspect", description=__doc__)
    parser.add_argument("files", metavar="REQUEST", nargs="+", help="JSON file or - for standard input")
    parser.add_argument("--call-id", help="Only inspect this Responses tool call ID")
    images = parser.add_mutually_exclusive_group()
    images.add_argument("--fixture", action="store_true", help="Use the probe's built-in PNG and markers")
    images.add_argument("--png", type=Path, help="Compare inline image bytes against this PNG")
    parser.add_argument("--text-marker", help="Check that the tool output contains this text")
    parser.add_argument("--json-marker", help="Check for this marker from the structured result")
    args = parser.parse_args(argv)

    expectations = {"text_marker": args.text_marker, "json_marker": args.json_marker}
    if args.fixture:
        expectations = {key: value if value is not None else fixture[key]
                        for key, value in expectations.items()}
        expectations["png_url"] = fixture["png_url"]
        args.call_id = args.call_id or fixture["call_id"]
    if args.png:
        try:
            data = args.png.read_bytes()
            if not data.startswith(PNG_SIGNATURE):
                raise ValueError("expected a PNG file")
        except (OSError, ValueError) as error:
            parser.error(f"{args.png}: {error}")
        expectations["png_url"] = "data:image/png;base64," + base64.b64encode(data).decode("ascii")

    observed_all = True
    for source in args.files:
        try:
            raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
            rows = inspect_document(json.loads(raw), source, call_id=args.call_id, **expectations)
        except (OSError, ValueError) as error:
            rows = [{"source": source, "status": "error", "reason": str(error)}]
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
            observed_all = observed_all and row["status"] == "observed"
    return 0 if observed_all else 2
