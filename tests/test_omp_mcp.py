import importlib.util
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_PATH = os.path.join(REPO_ROOT, "mcp", "omp-subagent", "omp_mcp_server.py")


def _load_server_module():
    spec = importlib.util.spec_from_file_location("omp_mcp_server", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestOmpMcpServer(unittest.TestCase):
    def test_stdio_initialize_and_tools_list(self):
        payload = (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            + "\n"
        )
        proc = subprocess.run(
            [sys.executable, SERVER_PATH],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["id"], 1)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "omp-subagent")
        self.assertEqual(lines[1]["id"], 2)
        self.assertEqual(lines[1]["result"]["tools"][0]["name"], "delegate_to_omp")

    def test_empty_prompt_returns_error(self):
        mod = _load_server_module()
        res = mod._run_omp({"prompt": "   "})
        self.assertTrue(res["isError"])
        self.assertIn("non-empty string", res["content"][0]["text"])

    def test_run_omp_passes_devnull_stdin_and_model(self):
        mod = _load_server_module()
        fake_proc = subprocess.CompletedProcess(
            args=["/fake/omp"], returncode=0, stdout="hello from omp\n", stderr=""
        )
        with mock.patch.object(mod, "_resolve_omp", return_value="/fake/omp"), mock.patch.object(
            mod.subprocess, "run", return_value=fake_proc
        ) as mock_run:
            res = mod._run_omp({"prompt": "say hi", "model": "deepseek/deepseek-flash:high"})

        self.assertFalse(res["isError"])
        self.assertIn("hello from omp", res["content"][0]["text"])
        self.assertIn("exit_code=0", res["content"][0]["text"])
        call_args, call_kwargs = mock_run.call_args
        self.assertEqual(
            call_args[0], ["/fake/omp", "-p", "--model", "deepseek/deepseek-flash:high", "say hi"]
        )
        self.assertEqual(call_kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
