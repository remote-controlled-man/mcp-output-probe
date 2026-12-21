import json
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp_output_probe import cli
from mcp_output_probe.fixture import B64, CALL_ID, MARKER, STRUCTURED
from mcp_output_probe.live import FIXTURE_RECEIPT, child_launch, missing_observation


ROOT = Path(__file__).resolve().parents[1]


class InstalledCLI(unittest.TestCase):
    def run_cli(self, *args, input=None):
        with tempfile.TemporaryDirectory() as workspace:
            return subprocess.run([sys.executable, "-I", "-m", "mcp_output_probe", *args],
                                  cwd=workspace, input=input, capture_output=True, text=True, timeout=10)

    def test_offline_example(self):
        result = self.run_cli("inspect", str(ROOT / "examples" / "responses.json"), "--fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["image"], "native")
        self.assertEqual(report["exact_png_count"], 1)
        self.assertTrue(report["text"])
        self.assertTrue(report["json_marker_visible"])

    def test_published_comparison_replays_all_three_routes(self):
        evidence = ROOT / "examples" / "compatibility.json"
        result = self.run_cli("inspect", str(evidence), "--fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        interactions = json.loads(evidence.read_text(encoding="utf-8"))["interactions"]
        self.assertEqual([row["request"] for row in rows], list(range(1, 13)))
        routes = []
        for record, row in zip(interactions, rows, strict=True):
            if record["fixture_case"] != "text-json":
                continue
            routes.append((record["client"], record["mode"]))
            self.assertEqual(row["image"], "native")
            self.assertEqual(row["exact_png_count"], 1)
            self.assertTrue(row["text"] and row["json_marker_visible"])
            output = record["request"]["body"]["input"][-1]["output"]
            lines = [line for p in output if p["type"] == "input_text" for line in p["text"].splitlines()]
            self.assertIn(MARKER, lines)
            self.assertEqual(json.loads(lines[-1]), STRUCTURED)
        self.assertCountEqual(routes, [("codex", "direct"), ("opencode", "direct"), ("opencode", "code")])

    def test_missing_call_is_inconclusive(self):
        result = self.run_cli("inspect", "--fixture", "-", input='{"input": []}')
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "inconclusive")
        self.assertNotIn("image", report)

    def test_observed_json_only_result_is_missing_an_image(self):
        request = {"input": [{"type": "function_call_output", "call_id": CALL_ID,
                              "output": json.dumps(STRUCTURED)}]}
        result = self.run_cli("inspect", "--fixture", "-", input=json.dumps(request))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["image"], "missing")
        self.assertFalse(report["text"])
        self.assertTrue(report["json_marker_visible"])


class StudyVerification(unittest.TestCase):
    def test_stable_typed_evidence_requires_an_explicit_scope(self):
        command = [sys.executable, "-I", str(ROOT / "examples" / "verify.py"), "--typed"]
        data = json.loads((ROOT / "examples" / "typed.json").read_text(encoding="utf-8"))
        data["interactions"] = [r for r in data["interactions"] if "alpha" not in r["client_version"]]
        with tempfile.TemporaryDirectory() as workspace:
            stable = Path(workspace) / "stable.json"
            stable.write_text(json.dumps(data), encoding="utf-8")
            result = subprocess.run([*command, str(stable)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            result = subprocess.run([*command, "--stable-only", str(stable)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("12/12", result.stdout)

    def test_typed_study_checks_both_sides_of_each_single_call(self):
        command = [sys.executable, "-I", str(ROOT / "examples" / "verify.py"), "--typed"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("16/16", result.stdout)
        example = ROOT / "examples" / "typed.json"
        for change in ("schema", "value", "repeat", "caption", "image", "script", "version", "key", "case"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as workspace:
                data = json.loads(example.read_text(encoding="utf-8"))
                row = next(r for r in data["interactions"] if r["client"] == "codex" and r["mode"] == "code")
                receipt, = row["fixture_calls"]
                call, reply = row["request"]["body"]["input"]
                if change == "schema":
                    receipt["outputSchema"]["required"].remove("width")
                elif change == "value":
                    receipt["result"]["structuredContent"]["width"] = True
                elif change == "repeat":
                    row["fixture_calls"].append(receipt)
                elif change == "caption":
                    reply["output"][1]["text"] = ""
                elif change == "image":
                    reply["output"].append(reply["output"][2])
                elif change == "script":
                    call["input"] = "text('mcp-output-probe-text')"
                elif change == "version":
                    row["client_version"] = "codex-cli 0.180.0-alpha.13"
                elif change == "key":
                    block = reply["output"][-1]
                    block["text"] = '{"width":9,' + block["text"][1:]
                else:
                    data["interactions"].pop()
                altered = Path(workspace) / "typed.json"
                altered.write_text(json.dumps(data), encoding="utf-8")
                result = subprocess.run([*command, str(altered)], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("FAIL", result.stderr)

    def test_verifier_identifies_failed_trial_metadata(self):
        example = ROOT / "examples" / "compatibility.json"
        command = [sys.executable, "-I", str(ROOT / "examples" / "verify.py")]
        for field, value in (("client_version", None), ("client_exit", 1), ("client_exit", False),
                             ("status", "inconclusive"), ("fixture_called", False), ("scripted_tool_call", False)):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as workspace:
                data = json.loads(example.read_text(encoding="utf-8"))
                data["interactions"][0][field] = value
                altered = Path(workspace) / "sample.json"
                altered.write_text(json.dumps(data), encoding="utf-8")
                result = subprocess.run([*command, str(altered)], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"codex / direct / mixed: {field}", result.stderr)

    def test_verifier_checks_fields_route_and_coverage(self):
        example = ROOT / "examples" / "compatibility.json"
        command = [sys.executable, "-I", str(ROOT / "examples" / "verify.py")]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("12/12", result.stdout)
        for change in ("field", "route", "duplicate", "receipt", "png"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as workspace:
                data = json.loads(example.read_text(encoding="utf-8"))
                rows = data["interactions"]
                call, reply = rows[-1]["request"]["body"]["input"]
                if change == "field":
                    reply["output"][0]["text"] = MARKER + "\n" + json.dumps({**STRUCTURED, "width": 7})
                elif change == "route":
                    call["input"] = "return 42"
                elif change == "duplicate":
                    rows[0] = rows[1]
                elif change == "receipt":
                    rows[-1]["fixture_called"] = False
                else:
                    reply["output"][1]["image_url"] = "data:image/png;base64,YQ=="
                altered = Path(workspace) / "sample.json"
                altered.write_text(json.dumps(data), encoding="utf-8")
                result = subprocess.run([*command, str(altered)], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("FAIL", result.stderr)


class StdioFixture(unittest.TestCase):
    def test_fixture_does_not_report_success_if_the_call_cannot_be_recorded(self):
        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace)
            _, env = child_launch("opencode", "opencode", root, "http://127.0.0.1:1/v1", "mixed")
            command = json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"]["servers"]["fixtureprobe"]["command"]
            (root / FIXTURE_RECEIPT).mkdir()
            request = {"id": 1, "method": "tools/call", "params": {"name": "read_probe", "arguments": {}}}
            run = subprocess.run(command, input=json.dumps(request) + "\n", capture_output=True, text=True, timeout=10)
            self.assertNotIn('"result"', run.stdout)
            self.assertIn("Could not record fixture invocation", run.stderr)
            self.assertNotEqual(run.returncode, 0)

    def test_typed_routes_opt_in_only_to_the_requested_client_intervention(self):
        for mode in ("direct", "code", "mixed-output"):
            with tempfile.TemporaryDirectory() as workspace:
                args, _ = child_launch("codex", "codex", Path(workspace), "http://127.0.0.1:1/v1",
                                       "mirror-json", mode=mode)
                enabled = [args[i + 1] for i, arg in enumerate(args) if arg == "--enable"]
                expected = {"direct": [], "code": ["code_mode"], "mixed-output": ["mcp_direct_call_mixed_output"]}
                self.assertEqual(enabled, expected[mode])
        for mode in ("direct", "code", "direct-plugin", "code-plugin"):
            with tempfile.TemporaryDirectory() as workspace:
                _, env = child_launch("opencode", "opencode", Path(workspace), "http://127.0.0.1:1/v1",
                                      "mirror-json", mode=mode)
                config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
                server = config["mcp"]["servers"]["fixtureprobe"]
                self.assertIs(server.get("codemode"), False if mode.startswith("direct") else None)
                self.assertEqual("execute" in [p["action"] for p in config["permissions"]], mode.startswith("direct"))
                if mode.endswith("-plugin"):
                    plugin, = config["plugins"]
                    self.assertTrue((Path(plugin) / "index.js").is_file())
                else:
                    self.assertNotIn("plugins", config)

    def test_receipt_captures_the_listed_schema_and_each_actual_result(self):
        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace)
            _, env = child_launch("opencode", "opencode", root, "http://127.0.0.1:1/v1", "mixed")
            command = json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"]["servers"]["fixtureprobe"]["command"]
            messages = [{"id": 1, "method": "tools/list"}] + [
                {"id": i, "method": "tools/call", "params": {"name": "read_probe", "arguments": {}}}
                for i in (2, 3)]
            run = subprocess.run(command, input="".join(json.dumps(m) + "\n" for m in messages),
                                 capture_output=True, text=True, check=True, timeout=10)
            tools, first, second = [json.loads(line)["result"] for line in run.stdout.splitlines()]
            receipts = (root / FIXTURE_RECEIPT).read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(line) for line in receipts], [
                {"outputSchema": tools["tools"][0]["outputSchema"], "result": result}
                for result in (first, second)])

    def test_code_mode_uses_opencode_defaults_for_mcp_and_execute(self):
        with tempfile.TemporaryDirectory() as workspace:
            _, env = child_launch("opencode", "opencode", Path(workspace),
                                  "http://127.0.0.1:1/v1", "mixed", mode="code")
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        self.assertNotIn("codemode", config["mcp"]["servers"]["fixtureprobe"])
        self.assertNotIn("execute", [rule["action"] for rule in config["permissions"]])

    def test_codex_allows_the_fixture_without_interactive_approval(self):
        with tempfile.TemporaryDirectory() as workspace:
            args, _ = child_launch("codex", "codex", Path(workspace), "http://127.0.0.1:1/v1", "mixed")
        settings = dict(args[index + 1].split("=", 1) for index, value in enumerate(args) if value == "-c")
        self.assertEqual(settings["approval_policy"], '"never"')
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertEqual(settings.get("mcp_servers.fixtureprobe.tools.read_probe.approval_mode"), '"approve"')

    def test_launchers_configure_an_executable_installed_fixture(self):
        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "read_probe", "arguments": {}}},
        ]
        payload = "".join(json.dumps({"jsonrpc": "2.0", **request}) + "\n" for request in requests)
        for client in ("codex", "opencode"):
            for case in ("mixed", "without-json", "mirror-json", "text-json"):
                with self.subTest(client=client, case=case), tempfile.TemporaryDirectory() as workspace:
                    args, env = child_launch(client, client, Path(workspace), "http://127.0.0.1:1/v1", case)
                    if client == "codex":
                        settings = dict(args[index + 1].split("=", 1) for index, value in enumerate(args)
                                        if value == "-c")
                        command = [json.loads(settings["mcp_servers.fixtureprobe.command"]),
                                   *json.loads(settings["mcp_servers.fixtureprobe.args"])]
                    else:
                        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
                        command = config["mcp"]["servers"]["fixtureprobe"]["command"]
                    result = subprocess.run(command, cwd=workspace, env=env, input=payload,
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    hello, tools, call = (json.loads(line)["result"] for line in result.stdout.splitlines())
                    self.assertEqual(hello["protocolVersion"], "2025-11-25")
                    self.assertEqual(tools["tools"][0]["name"], "read_probe")
                    self.assertEqual(call["content"][0], {"type": "text", "text": MARKER})
                    self.assertEqual(call["content"][1], {"type": "image", "mimeType": "image/png", "data": B64})
                    self.assertTrue((Path(workspace) / FIXTURE_RECEIPT).exists())
                    structured = case in ("mixed", "mirror-json")
                    self.assertEqual("outputSchema" in tools["tools"][0], structured)
                    self.assertEqual("structuredContent" in call, structured)
                    if structured:
                        self.assertEqual(call["structuredContent"], STRUCTURED)
                    as_text = case in ("mirror-json", "text-json")
                    self.assertEqual(len(call["content"]), 3 if as_text else 2)
                    if as_text:
                        self.assertEqual(call["content"][2]["type"], "text")
                        self.assertEqual(json.loads(call["content"][2]["text"]), STRUCTURED)


class Comparison(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "live CLI trials use POSIX processes")
    def test_version_survives_a_slow_first_launch(self):
        with tempfile.TemporaryDirectory() as workspace:
            cli_path = Path(workspace) / "codex"
            cli_path.write_text('#!/bin/sh\nsleep 5.3\necho "codex-cli 0.179.0"\n', encoding="utf-8")
            cli_path.chmod(0o700)
            self.assertEqual(cli.client_version(str(cli_path)), "codex-cli 0.179.0")

    def test_typed_matrix_keeps_stable_and_preview_controls_separate(self):
        for preview in (False, True):
            stdout = io.StringIO()
            options = ["--preview-codex", "/tmp/preview/codex"] if preview else []
            with redirect_stdout(stdout), patch.object(cli.shutil, "which", return_value=None):
                status = cli.main(["typed", *options])
            self.assertEqual(status, 2)
            rows = [json.loads(line) for line in stdout.getvalue().splitlines()]
            routes = [("codex", "direct"), ("codex", "code"), ("opencode", "direct"),
                      ("opencode", "direct-plugin"), ("opencode", "code"), ("opencode", "code-plugin")]
            if preview:
                routes.extend([("codex", "preview-direct"), ("codex", "mixed-output")])
            self.assertEqual([(r["client"], r["mode"], r["fixture_case"]) for r in rows],
                             [(client, mode, case) for client, mode in routes for case in ("mixed", "mirror-json")])
            self.assertTrue(all(r["status"] == "blocked" for r in rows))

    def test_both_opencode_modes_keep_separate_rows_even_when_blocked(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch.object(cli.shutil, "which", return_value=None):
            status = cli.main(["compare", "--opencode-mode", "both", "--format", "jsonl"])
        rows = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(status, 2)
        self.assertEqual([(r["client"], r["mode"], r["fixture_case"]) for r in rows],
                         [(client, mode, case) for client, mode in
                          [("codex", "direct"), ("opencode", "direct"), ("opencode", "code")]
                          for case in ("mixed", "without-json", "mirror-json", "text-json")])

    def test_text_json_probe_selects_only_the_compatible_case(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch.object(cli.shutil, "which", return_value=None):
            status = cli.main(["probe", "--text-json"])
        rows = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(status, 2)
        self.assertEqual([(row["client"], row["fixture_case"]) for row in rows],
                         [("codex", "text-json"), ("opencode", "text-json")])

    def test_comparison_runs_each_available_case_and_reports_missing_client(self):
        def trial(client, binary, case, capture_dir, *, mode):
            self.assertEqual(mode, "direct")
            self.assertEqual(binary, "/tmp/codex")
            self.assertTrue(capture_dir.is_dir())
            return {"client": client, "fixture_case": case, "status": "observed",
                    "result": {"image": "native", "text": True, "json_marker_visible": False}}

        stdout = io.StringIO()
        with (tempfile.TemporaryDirectory() as workspace, redirect_stdout(stdout),
              patch.object(cli.shutil, "which", side_effect=["/tmp/codex", None]),
              patch.object(cli, "listener_blocker", return_value=None),
              patch.object(cli, "client_version", return_value="codex-cli test"),
              patch.object(cli, "run_client", side_effect=trial)):
            status = cli.main(["compare", "--capture-dir", str(Path(workspace) / "captures"), "--format", "jsonl"])

        rows = [json.loads(row) for row in stdout.getvalue().splitlines()]
        cases = ["mixed", "without-json", "mirror-json", "text-json"]
        self.assertEqual(status, 2)
        self.assertEqual([row["fixture_case"] for row in rows], cases * 2)
        self.assertEqual([row["status"] for row in rows], ["observed"] * 4 + ["blocked"] * 4)
        self.assertTrue(all(row["client_version"] == "codex-cli test" for row in rows[:4]))
        self.assertTrue(all("result" not in row for row in rows[4:]))

    def test_blocked_comparison_does_not_create_a_capture_directory(self):
        stdout = io.StringIO()
        with (tempfile.TemporaryDirectory() as workspace, redirect_stdout(stdout),
              patch.object(cli.shutil, "which", return_value="/tmp/codex"),
              patch.object(cli, "listener_blocker", return_value="loopback denied"),
              patch.object(cli, "run_client") as launch):
            capture_dir = Path(workspace) / "captures"
            status = cli.main(["compare", "--client", "codex", "--capture-dir", str(capture_dir)])
            self.assertFalse(capture_dir.exists())
            launch.assert_not_called()
        self.assertEqual(status, 2)
        self.assertIn("PNG", stdout.getvalue())
        self.assertEqual(stdout.getvalue().count("loopback denied"), 4)

    def test_tool_error_cannot_count_as_an_observation(self):
        reason = missing_observation(requests=2, tool_offered=True, fixture_called=False, captured=True)
        self.assertEqual(reason, "the fixture tool was not invoked")
        self.assertIsNone(missing_observation(requests=2, tool_offered=True, fixture_called=True, captured=True))


if __name__ == "__main__":
    unittest.main()
