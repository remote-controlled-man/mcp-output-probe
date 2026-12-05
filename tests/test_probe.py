import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp_output_probe.fixture import CALL_ID, MARKER, STRUCTURED
from mcp_output_probe.live import child_launch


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
                    self.assertEqual("structuredContent" in call, case != "without-json")
                    if case == "mirror-json":
                        self.assertEqual(json.loads(call["content"][2]["text"]), STRUCTURED)


if __name__ == "__main__":
    unittest.main()
