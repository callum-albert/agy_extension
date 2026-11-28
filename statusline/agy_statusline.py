#!/usr/bin/env python3
"""Custom Antigravity CLI /statusline script showing live context, 5h quota est, and alerts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CORE_DIR = ROOT_DIR / "agy-plugin" / "tokcost" / "scripts"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from tokcost_core import (  # noqa: E402
    context_status_badge,
    evaluate_alerts,
    find_transcript_for_conversation,
    format_cost,
    format_tokens,
    load_config,
    parse_transcript,
)


def render_statusline(payload: dict) -> str:
    config = load_config()
    model_info = payload.get("model") or {}
    model_name = (
        model_info.get("display_name")
        or model_info.get("id")
        or payload.get("model_name")
        or "agy"
    )

    conv_id = str(payload.get("conversation_id") or payload.get("session_id") or "")
    transcript_path = find_transcript_for_conversation(conv_id)

    ctx_window = payload.get("context_window")
    used_pct = None
    if isinstance(ctx_window, dict):
        used_pct = ctx_window.get("used_percentage")

    parts = [f"[{model_name}]"]

    if transcript_path is not None:
        summary = parse_transcript(transcript_path, config)
        alerts = evaluate_alerts(summary, config)
        ctx_tokens = summary.latest_context_tokens
        badge = context_status_badge(ctx_tokens, config)
        ctx_str = f"ctx {format_tokens(ctx_tokens)}"
        if isinstance(used_pct, (int, float)):
            ctx_str += f" ({used_pct:.0f}%)"
        parts.append(f"{badge} {ctx_str}")

        t = summary.turn
        s = summary.session
        turn_str = (
            f"本轮 in:{format_tokens(t.input_tokens)} "
            f"cache:{format_tokens(t.cache_read_tokens)} "
            f"out:{format_tokens(t.output_tokens)}"
        )
        if config.get("show_5h_quota_estimate", True):
            turn_str += f" (5h ~{t.quota_5h_pct:.2f}%)"
        parts.append(turn_str)

        sess_str = (
            f"会话 in:{format_tokens(s.input_tokens)} "
            f"out:{format_tokens(s.output_tokens)}"
        )
        if config.get("show_5h_quota_estimate", True):
            sess_str += f" 5h ~{s.quota_5h_pct:.1f}%"
        if config.get("show_equivalent_cost", True):
            sess_str += f" {format_cost(s.cost_usd, config)}"
        parts.append(sess_str)

        if alerts:
            has_crit = any(a.level == "critical" for a in alerts)
            alert_tag = "🚨 建议/compact或新开会话" if has_crit else f"⚠️ {len(alerts)}项提醒"
            parts.append(alert_tag)
    else:
        if isinstance(used_pct, (int, float)):
            parts.append(f"ctx {used_pct:.0f}%")
        total_in = payload.get("total_input_tokens")
        total_out = payload.get("total_output_tokens")
        if total_in is not None or total_out is not None:
            parts.append(
                f"in:{format_tokens(int(total_in or 0))} out:{format_tokens(int(total_out or 0))}"
            )

    return " | ".join(parts)


def main() -> int:
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        line = render_statusline(payload)
    except Exception:
        line = "[tokcost]"
    sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
