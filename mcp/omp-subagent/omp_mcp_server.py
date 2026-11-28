#!/usr/bin/env python3
"""Minimal zero-dependency MCP stdio server wrapping `omp -p`."""

import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

SERVER_INFO = {"name": "omp-subagent", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "delegate_to_omp",
        "description": (
            "Delegate a simple or repetitive coding/text task to the `omp` (Oh-My-Pi) "
            "CLI using `omp -p`, optionally specifying a cheaper model."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "The task instruction to pass to `omp -p`.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model name/alias passed to `omp --model`.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional working directory for `omp`.",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "description": "Execution timeout in seconds (default: 180).",
                },
            },
            "required": ["prompt"],
        },
    }
]


def _resolve_omp() -> Optional[str]:
    found = shutil.which("omp")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/omp")
    return fallback if os.path.isfile(fallback) and os.access(fallback, os.X_OK) else None


def _run_omp(args: Dict[str, Any]) -> Dict[str, Any]:
    prompt = args.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return {
            "content": [{"type": "text", "text": "Error: `prompt` must be a non-empty string."}],
            "isError": True,
        }

    omp_bin = _resolve_omp()
    if not omp_bin:
        return {
            "content": [{"type": "text", "text": "Error: `omp` binary not found in PATH or ~/.local/bin/omp."}],
            "isError": True,
        }

    cmd: List[str] = [omp_bin, "-p"]
    model = args.get("model")
    if isinstance(model, str) and model.strip():
        cmd.extend(["--model", model.strip()])
    cmd.append(prompt)

    cwd = args.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        if not os.path.isdir(cwd):
            return {
                "content": [{"type": "text", "text": f"Error: `cwd` does not exist: {cwd}"}],
                "isError": True,
            }
        run_cwd = cwd
    else:
        run_cwd = os.getcwd()

    timeout = args.get("timeout_seconds", 180)
    if not isinstance(timeout, int) or timeout <= 0:
        timeout = 180

    start_ts = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=run_cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "content": [{"type": "text", "text": f"Error: `omp` timed out after {timeout}s."}],
            "isError": True,
        }
    except OSError as exc:
        return {
            "content": [{"type": "text", "text": f"Error launching `omp`: {exc}"}],
            "isError": True,
        }
    elapsed = time.monotonic() - start_ts

    output_parts = []
    if proc.stdout.strip():
        output_parts.append(proc.stdout.strip())
    if proc.stderr.strip():
        output_parts.append(f"[stderr]\n{proc.stderr.strip()}")
    output_parts.append(f"[omp_mcp_meta] exit_code={proc.returncode} elapsed_seconds={elapsed:.2f}")
    combined = "\n\n".join(output_parts)

    return {
        "content": [{"type": "text", "text": combined}],
        "isError": proc.returncode != 0,
    }


def _send(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(msg: Dict[str, Any]) -> None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    # Notifications have no `id` and expect no response.
    if req_id is None:
        return

    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        tool_name = params.get("name")
        if tool_name != "delegate_to_omp":
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            })
            return
        result = _run_omp(params.get("arguments") or {})
    else:
        _send({
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        })
        return

    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _send({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            })
            continue
        _handle_request(msg)


if __name__ == "__main__":
    main()
