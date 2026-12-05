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
from mcp_output_probe.fixture import CALL_ID, MARKER, STRUCTURED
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


class StdioFixture(unittest.TestCase):
    def test_launchers_configure_an_executable_installed_fixture(self):
        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "read_probe", "arguments": {}}},
        ]
        payload = "".join(json.dumps({"jsonrpc": "2.0", **request}) + "\n" for request in requests)
        for client in ("codex", "opencode"):
            for case in ("mixed", "without-json", "mirror-json"):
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
                    self.assertEqual(call["content"][0]["text"], MARKER)
                    self.assertEqual(call["content"][1]["mimeType"], "image/png")
                    self.assertTrue((Path(workspace) / FIXTURE_RECEIPT).exists())
                    self.assertEqual("structuredContent" in call, case != "without-json")
                    if case == "mirror-json":
                        self.assertEqual(json.loads(call["content"][2]["text"]), STRUCTURED)


class Comparison(unittest.TestCase):
    def test_comparison_runs_each_available_case_and_reports_missing_client(self):
        def trial(client, binary, case, capture_dir):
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
        cases = ["mixed", "without-json", "mirror-json"]
        self.assertEqual(status, 2)
        self.assertEqual([row["fixture_case"] for row in rows], cases * 2)
        self.assertEqual([row["status"] for row in rows], ["observed"] * 3 + ["blocked"] * 3)
        self.assertTrue(all(row["client_version"] == "codex-cli test" for row in rows[:3]))
        self.assertTrue(all("result" not in row for row in rows[3:]))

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
        self.assertEqual(stdout.getvalue().count("loopback denied"), 3)

    def test_tool_error_cannot_count_as_an_observation(self):
        reason = missing_observation(requests=2, tool_offered=True, fixture_called=False, captured=True)
        self.assertEqual(reason, "the fixture tool was not invoked")
        self.assertIsNone(missing_observation(requests=2, tool_offered=True, fixture_called=True, captured=True))


if __name__ == "__main__":
    unittest.main()
