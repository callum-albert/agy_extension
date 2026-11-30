#!/usr/bin/env python3
"""Ultra-lightweight agy CLI hook that records the active transcript path for agy-reader.

Runs in <15ms, performs a single atomic JSON write, never calls any model,
and always returns {} so it adds 0 tokens and 0 latency to the agent loop.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

STATE_DIR = Path.home() / ".gemini" / "antigravity-cli" / "plugin_data" / "agy-reader"
ACTIVE_FILE = STATE_DIR / "active.json"


def _resolve_workspace(payload: dict) -> str:
    ws = payload.get("workspacePaths") or []
    if isinstance(ws, list) and ws:
        return str(ws[0])
    cwd = payload.get("cwd")
    if cwd:
        return str(cwd)
    return ""


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        transcript_path = str(payload.get("transcriptPath") or "").strip()
        conv_id = str(payload.get("conversationId") or "").strip()
        event = sys.argv[1] if len(sys.argv) > 1 else str(payload.get("hookEventName") or "")

        if transcript_path:
            data = {
                "conversationId": conv_id,
                "transcriptPath": transcript_path,
                "workspace": _resolve_workspace(payload),
                "event": event,
                "updatedAt": time.time(),
            }
            _write_atomic(ACTIVE_FILE, data)
    except Exception:
        # Never interfere with agy CLI
        pass

    sys.stdout.write("{}")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
