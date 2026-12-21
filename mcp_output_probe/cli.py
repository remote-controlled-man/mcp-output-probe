"""Command-line interface."""

import argparse
import base64
import errno
import http.server
from importlib import metadata
from itertools import product
import json
from pathlib import Path
import shutil
import sys

from .fixture import CALL_ID, EXPECTATIONS, serve_fixture
from .live import Provider, client_version, run_client, self_test
from .responses_payload import PNG_SIGNATURE, inspect_document


CASE_FLAGS = {f"--{name}": name for name in ("without-json", "mirror-json", "text-json")}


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


def trial_groups(args):
    if args.command == "typed":
        yield "codex", shutil.which("codex"), ("direct", "code")
        yield "opencode", shutil.which("opencode"), ("direct", "direct-plugin", "code", "code-plugin")
        if args.preview_codex:
            preview = str(args.preview_codex.resolve())
            yield "codex", shutil.which(preview), ("preview-direct", "mixed-output")
        return
    if args.client in ("codex", "both"):
        yield "codex", shutil.which("codex"), ("direct",)
    if args.client in ("opencode", "both"):
        modes = ("direct", "code") if args.opencode_mode == "both" else (args.opencode_mode,)
        yield "opencode", shutil.which("opencode"), modes


def trial_reports(args):
    if args.command == "typed":
        cases = ("mixed", "mirror-json")
    else:
        cases = ("mixed", *CASE_FLAGS.values()) if args.command == "compare" else (args.case,)
    groups = list(trial_groups(args))
    available = any(binary for _, binary, _ in groups)
    blocker = listener_blocker() if available else None
    capture_dir = args.capture_dir
    if blocker is None and capture_dir is not None and available:
        capture_dir.mkdir(parents=True, exist_ok=True)
    for client, binary, modes in groups:
        reason = "executable not installed" if binary is None else blocker
        version = None if reason else client_version(binary)
        for mode, case in product(modes, cases):
            if reason:
                report = {"client": client, "fixture_case": case, "status": "blocked", "reason": reason}
            else:
                report = run_client(client, binary, case, capture_dir, mode=mode)
                report["client_version"] = version
                if args.command != "typed":
                    report.pop("fixture_calls", None)
            yield {**report, "mode": mode}


def print_comparison(reports):
    rows = [["Client", "Mode", "Case", "Status", "Text", "PNG", "JSON marker"]]
    for report in reports:
        rows.append([report["client"], report["mode"], report["fixture_case"], report["status"], "-", "-", "-"])
        result = report.get("result")
        if result is not None:
            rows[-1][4:] = ["yes" if result["text"] else "no", result["image"],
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
            print(f"{report['client']} / {report['mode']} / {report['fixture_case']}: {detail}")


def probe_clients(args):
    reports = trial_reports(args)
    if args.command == "compare" and args.format == "table":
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
    for flag, case in CASE_FLAGS.items():
        cases.add_argument(flag, action="store_const", dest="case", const=case)
    probe.add_argument("--capture-dir", type=Path, help="Save matched request JSON to this directory")
    probe.set_defaults(case="mixed")

    compare = commands.add_parser("compare", help="Run all fixture cases and report the comparison")
    compare.add_argument("--client", choices=("both", "codex", "opencode"), default="both")
    compare.add_argument("--capture-dir", type=Path, default=Path("captures"),
                         help="Save matched request JSON to this directory (default: captures)")
    compare.add_argument("--format", choices=("table", "jsonl"), default="table")
    for command in (probe, compare):
        command.add_argument("--opencode-mode", choices=("direct", "code", "both"), default="direct",
                             help="OpenCode route. 'code' uses the client's default Code Mode via execute")

    typed = commands.add_parser("typed", help="Compare schema-bearing results with and without client support (JSONL)")
    typed.add_argument("--capture-dir", type=Path, default=Path("captures"), help="Save matched request JSON here")
    typed.add_argument("--preview-codex", type=Path, help="Also test this Codex executable with mixed output off and on")
    commands.add_parser("self-test", help="Run the socket-free smoke checks")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Accept the original prototype invocations in existing scripts.
    if argv == ["--self-test"]:
        argv = ["self-test"]
    elif argv and argv[0] == "--fixture":
        case = argv[1:] or ["--mixed"]
        if len(case) != 1 or case[0] not in ("--mixed", *CASE_FLAGS):
            print("Invalid fixture case", file=sys.stderr)
            return 2
        serve_fixture(case[0][2:])
        return 0
    elif argv and argv[0].split("=", 1)[0] in ("--client", "--capture-dir", *CASE_FLAGS):
        argv = ["probe", *argv]

    parser = argument_parser()
    args = parser.parse_args(argv)
    if args.command == "inspect":
        return inspect_files(args)
    if args.command in ("probe", "compare", "typed"):
        if args.command != "typed" and args.client == "codex" and args.opencode_mode != "direct":
            parser.error("--opencode-mode requires OpenCode")
        return probe_clients(args)
    if args.command == "self-test":
        self_test()
    else:
        parser.print_help()
    return 0
