"""Command-line interface."""

import argparse
import base64
import errno
import http.server
from importlib import metadata
import json
from pathlib import Path
import shutil
import sys

from .fixture import CALL_ID, EXPECTATIONS, serve_fixture
from .live import Provider, client_version, run_client, self_test
from .responses_payload import PNG_SIGNATURE, inspect_document


def inspect_files(args):
    expectations = {"text_marker": args.text_marker, "json_marker": args.json_marker}
    if args.fixture:
        expectations = {key: value if value is not None else EXPECTATIONS[key]
                        for key, value in expectations.items()}
        expectations["png_url"] = EXPECTATIONS["png_url"]
        args.call_id = args.call_id or CALL_ID
    if args.png:
        try:
            data = args.png.read_bytes()
            if not data.startswith(PNG_SIGNATURE):
                raise ValueError("expected a PNG file")
        except (OSError, ValueError) as error:
            print(f"{args.png}: {error}", file=sys.stderr)
            return 2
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


def listener_blocker():
    try:
        with http.server.HTTPServer(("127.0.0.1", 0), Provider):
            pass
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.EACCES):
            raise
        return "this runtime cannot start a local test endpoint on 127.0.0.1"
    return None


def trial_reports(selected, cases, capture_dir):
    clients = ("codex", "opencode") if selected == "both" else (selected,)
    binaries = {client: shutil.which(client) for client in clients}
    blocker = listener_blocker() if any(binaries.values()) else None
    if blocker is None and capture_dir is not None and any(binaries.values()):
        capture_dir.mkdir(parents=True, exist_ok=True)
    for client in clients:
        binary = binaries[client]
        if binary is None or blocker is not None:
            reason = "executable not installed" if binary is None else blocker
            for case in cases:
                yield {"client": client, "fixture_case": case, "status": "blocked", "reason": reason}
            continue
        version = client_version(binary)
        for case in cases:
            report = run_client(client, binary, case, capture_dir)
            report["client_version"] = version
            yield report


def print_comparison(reports):
    rows = [["Client", "Case", "Status", "Text", "PNG", "JSON marker"]]
    for report in reports:
        rows.append([report["client"], report["fixture_case"], report["status"], "-", "-", "-"])
        result = report.get("result")
        if result is not None:
            rows[-1][3:] = ["yes" if result["text"] else "no", result["image"],
                            "yes" if result["json_marker_visible"] else "no"]
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    versions = {report["client"]: report["client_version"] for report in reports if report.get("client_version")}
    for client, version in versions.items():
        print(f"{client}: {version}")
    for report in reports:
        detail = report.get("request_file") or report.get("reason")
        if detail:
            print(f"{report['client']} / {report['fixture_case']}: {detail}")


def probe_clients(args):
    comparing = args.command == "compare"
    cases = ("mixed", "without-json", "mirror-json") if comparing else (args.case,)
    reports = trial_reports(args.client, cases, args.capture_dir)
    if comparing and args.format == "table":
        rows = list(reports)
        print_comparison(rows)
        return 0 if all(report["status"] == "observed" for report in rows) else 2

    observed_all = True
    for report in reports:
        print(json.dumps(report), flush=True)
        observed_all = observed_all and report["status"] == "observed"
    return 0 if observed_all else 2


def argument_parser():
    parser = argparse.ArgumentParser(prog="mcp-output-probe",
                                     description="Check what reaches the model after an MCP tool call.")
    try:
        version = metadata.version("mcp-output-probe")
    except metadata.PackageNotFoundError:
        version = "source checkout"
    parser.add_argument("--version", action="version", version=f"%(prog)s {version}")
    commands = parser.add_subparsers(dest="command")

    inspect = commands.add_parser("inspect", help="Inspect captured Responses requests")
    inspect.add_argument("files", metavar="REQUEST", nargs="+", help="JSON file or - for standard input")
    inspect.add_argument("--call-id", help="Only inspect this Responses tool call ID")
    images = inspect.add_mutually_exclusive_group()
    images.add_argument("--fixture", action="store_true", help="Check for the built-in PNG and markers")
    images.add_argument("--png", type=Path, help="Compare inline image bytes against this PNG")
    inspect.add_argument("--text-marker", help="Check for this text in the tool output")
    inspect.add_argument("--json-marker", help="Check for this marker from the structured result")

    probe = commands.add_parser("probe", help="Run Codex and OpenCode V2 against a local mock")
    probe.add_argument("--client", choices=("both", "codex", "opencode"), default="both")
    cases = probe.add_mutually_exclusive_group()
    cases.add_argument("--mirror-json", action="store_const", dest="case", const="mirror-json")
    cases.add_argument("--without-json", action="store_const", dest="case", const="without-json")
    probe.add_argument("--capture-dir", type=Path, help="Save matched request JSON to this directory")
    probe.set_defaults(case="mixed")

    compare = commands.add_parser("compare", help="Run all three fixture cases and report the comparison")
    compare.add_argument("--client", choices=("both", "codex", "opencode"), default="both")
    compare.add_argument("--capture-dir", type=Path, default=Path("captures"),
                         help="Save matched request JSON to this directory (default: captures)")
    compare.add_argument("--format", choices=("table", "jsonl"), default="table")

    commands.add_parser("self-test", help="Run the socket-free smoke checks")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Accept the original prototype invocations in existing scripts.
    if argv == ["--self-test"]:
        argv = ["self-test"]
    elif argv and argv[0] == "--fixture":
        case = argv[1:] or ["--mixed"]
        if case not in (["--mixed"], ["--mirror-json"], ["--without-json"]):
            print("Invalid fixture case", file=sys.stderr)
            return 2
        serve_fixture(case[0][2:])
        return 0
    elif argv and argv[0].split("=", 1)[0] in ("--client", "--mirror-json", "--without-json", "--capture-dir"):
        argv = ["probe", *argv]

    parser = argument_parser()
    args = parser.parse_args(argv)
    if args.command == "inspect":
        return inspect_files(args)
    if args.command in ("probe", "compare"):
        return probe_clients(args)
    if args.command == "self-test":
        self_test()
    else:
        parser.print_help()
    return 0
