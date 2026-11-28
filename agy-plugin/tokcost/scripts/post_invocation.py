#!/usr/bin/env python3
"""Antigravity CLI PostInvocation hook for per-turn & session token reporting."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from tokcost_core import (  # noqa: E402
    evaluate_alerts,
    format_inline_markdown,
    load_config,
    parse_transcript,
)


def _make_alert_response(markdown: str) -> dict:
    # agy 1.5.18 hides plain systemMessage from the TUI and panics on
    # metadata.user_markdown ("cannot convert string to message").
    # errorMessage.userMessage renders visibly in the TUI with 0 tokens sent to
    # the model, so we use it strictly for actionable warnings/alerts.
    return {
        "injectSteps": [
            {
                "errorMessage": {
                    "userMessage": markdown,
                }
            }
        ]
    }


def handle_hook(payload: dict) -> dict:
    transcript_path = payload.get("transcriptPath") or ""
    if not transcript_path:
        return {}

    config = load_config()
    summary = parse_transcript(transcript_path, config)
    if not summary.has_planner_response:
        return {}

    alerts_cfg = config.get("alerts", {})
    inv_warn = int(alerts_cfg.get("turn_invocations_warn", 12))

    # Mid-turn: only alert right when hitting the runaway-loop threshold.
    if summary.last_planner_has_tool_calls:
        if summary.turn.invocations == inv_warn:
            alerts = evaluate_alerts(summary, config)
            if alerts:
                markdown = format_inline_markdown(summary, alerts, config, mid_turn=True)
                return _make_alert_response(markdown)
        return {}

    # End of turn: show inline banner in TUI (enabled by default).
    alerts = evaluate_alerts(summary, config)
    always_inline = bool(config.get("always_show_inline_banner", True))
    if not alerts and not always_inline:
        return {}

    markdown = format_inline_markdown(summary, alerts, config, mid_turn=False)
    return _make_alert_response(markdown)


def _debug_log(msg: str) -> None:
    if os.environ.get("TOKCOST_DEBUG") == "1":
        try:
            with open("/tmp/tokcost_debug.log", "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            pass


def main() -> int:
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        _debug_log(f"IN: {json.dumps(payload, ensure_ascii=False)}")
        result = handle_hook(payload)
        _debug_log(f"OUT: {json.dumps(result, ensure_ascii=False)}")
    except Exception as exc:
        _debug_log(f"ERR: {exc!r}")
        result = {}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
