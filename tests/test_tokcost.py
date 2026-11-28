#!/usr/bin/env python3
"""Unit and integration tests for tokcost Antigravity CLI plugin."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_DIR / "agy-plugin" / "tokcost" / "scripts"
HOOK_SCRIPT = SCRIPTS_DIR / "post_invocation.py"
STATUSLINE_SCRIPT = REPO_DIR / "statusline" / "agy_statusline.py"

sys.path.insert(0, str(SCRIPTS_DIR))

from tokcost_core import (  # noqa: E402
    evaluate_alerts,
    format_inline_markdown,
    load_config,
    parse_transcript,
)


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for item in entries:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


class TokcostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(user_path=None)

    def test_multi_turn_parsing_and_quota_math(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "transcript.jsonl"
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "turn 1"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 10000,
                        "cache_read_tokens": 0,
                        "output_tokens": 500,
                        "tool_calls": [{"name": "read_file"}],
                    },
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 2000,
                        "cache_read_tokens": 10000,
                        "output_tokens": 1000,
                    },
                    {"type": "USER_INPUT", "content": "turn 2"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 5000,
                        "cache_read_tokens": 15000,
                        "output_tokens": 800,
                    },
                ],
            )
            summary = parse_transcript(tpath, self.config)
            self.assertEqual(summary.turn_count, 2)
            self.assertFalse(summary.last_planner_has_tool_calls)
            # Turn 2 stats
            self.assertEqual(summary.turn.input_tokens, 5000)
            self.assertEqual(summary.turn.cache_read_tokens, 15000)
            self.assertEqual(summary.turn.output_tokens, 800)
            self.assertEqual(summary.turn.invocations, 1)
            # Session stats
            self.assertEqual(summary.session.input_tokens, 17000)
            self.assertEqual(summary.session.cache_read_tokens, 25000)
            self.assertEqual(summary.session.output_tokens, 2300)
            self.assertEqual(summary.latest_context_tokens, 20000)
            self.assertEqual(summary.prev_turn_context_tokens, 12000)
            # 5h effective tokens for turn 2: 5000 + 15000*0.1 + 800*5 = 10500
            # quota_5h_effective_tokens for neon = 2,000,000 -> 0.525%
            self.assertAlmostEqual(summary.turn.quota_5h_pct, 0.525, places=3)
            alerts = evaluate_alerts(summary, self.config)
            self.assertEqual(alerts, [])

    def test_alerts_context_critical_and_spike_and_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "transcript.jsonl"
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "turn 1"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 30000,
                        "cache_read_tokens": 0,
                        "output_tokens": 500,
                    },
                    {"type": "USER_INPUT", "content": "turn 2"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 140000,
                        "cache_read_tokens": 30000,
                        "output_tokens": 16000,
                    },
                ],
            )
            summary = parse_transcript(tpath, self.config)
            alerts = evaluate_alerts(summary, self.config)
            codes = {a.code for a in alerts}
            self.assertIn("context_critical", codes)
            self.assertIn("context_spike", codes)
            self.assertIn("turn_uncached_input", codes)
            self.assertIn("turn_output", codes)
            self.assertIn("turn_quota_5h", codes)
            md = format_inline_markdown(summary, alerts, self.config)
            self.assertNotIn("\n", md)
            self.assertNotIn("*", md)
            self.assertNotIn("`", md)
            self.assertIn("🔴 上下文大小", md)
            self.assertIn("🔴 本次token", md)
            self.assertNotIn("5h额度", md)

    def test_hook_silent_mid_turn_and_emits_on_final(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "transcript.jsonl"
            # Mid-turn (has tool_calls)
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "hi"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 5000,
                        "cache_read_tokens": 0,
                        "output_tokens": 200,
                        "tool_calls": [{"name": "run_command"}],
                    },
                ],
            )
            proc = subprocess.run(
                [sys.executable, str(HOOK_SCRIPT)],
                input=json.dumps({"transcriptPath": str(tpath)}),
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(json.loads(proc.stdout), {})

            # Final normal response -> emits inline banner via systemMessage.metadata.user_markdown
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "hi"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 5000,
                        "cache_read_tokens": 0,
                        "output_tokens": 200,
                        "tool_calls": [{"name": "run_command"}],
                    },
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 1000,
                        "cache_read_tokens": 5000,
                        "output_tokens": 400,
                    },
                ],
            )
            isolated_env = {**os.environ, "HOME": tmp}
            proc2 = subprocess.run(
                [sys.executable, str(HOOK_SCRIPT)],
                input=json.dumps({"transcriptPath": str(tpath)}),
                text=True,
                capture_output=True,
                check=True,
                env=isolated_env,
            )
            out2 = json.loads(proc2.stdout)
            steps2 = out2.get("injectSteps", [])
            self.assertEqual(len(steps2), 1)
            sys2 = steps2[0]["systemMessage"]
            self.assertEqual(sys2["systemMessage"], "")
            md2 = sys2["metadata"]["user_markdown"]
            self.assertNotIn("\n", md2)
            self.assertNotIn("*", md2)
            self.assertNotIn("`", md2)
            self.assertIn("🟢 上下文大小", md2)
            self.assertIn("🟢 本次token", md2)
            self.assertIn("(缓存45%)", md2)
            self.assertNotIn("5h额度", md2)

            # Final response with alert (context critical -> includes alert)
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "hi"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 170000,
                        "cache_read_tokens": 0,
                        "output_tokens": 400,
                    },
                ],
            )
            proc3 = subprocess.run(
                [sys.executable, str(HOOK_SCRIPT)],
                input=json.dumps({"transcriptPath": str(tpath)}),
                text=True,
                capture_output=True,
                check=True,
            )
            out = json.loads(proc3.stdout)
            steps = out.get("injectSteps", [])
            self.assertEqual(len(steps), 1)
            md = steps[0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertNotIn("\n", md)
            self.assertIn("🔴 上下文大小", md)
            self.assertIn("🔴 本次token", md)
            self.assertNotIn("5h额度", md)

    def test_high_total_tokens_with_high_cache_is_green_and_low_cache_is_red(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "transcript.jsonl"
            # 10 invocations x 60k = 600k+ total tokens, 95% cache hit -> should be green
            entries = [{"type": "USER_INPUT", "content": "multi step"}]
            for _ in range(10):
                entries.append(
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 3000,
                        "cache_read_tokens": 57000,
                        "output_tokens": 500,
                    }
                )
            _write_jsonl(tpath, entries)
            summary = parse_transcript(tpath, self.config)
            alerts = evaluate_alerts(summary, self.config)
            md = format_inline_markdown(summary, alerts, self.config)
            self.assertIn("🟢 上下文大小 60.0k", md)
            self.assertIn("🟢 本次token 605.0k (缓存95%)", md)

            # Turn 2 with 40k context and 20% cache hit -> low_cache_hit -> red
            _write_jsonl(
                tpath,
                [
                    {"type": "USER_INPUT", "content": "turn 1"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 35000,
                        "cache_read_tokens": 0,
                        "output_tokens": 500,
                    },
                    {"type": "USER_INPUT", "content": "turn 2"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-medium",
                        "input_tokens": 32000,
                        "cache_read_tokens": 8000,
                        "output_tokens": 500,
                    },
                ],
            )
            summary2 = parse_transcript(tpath, self.config)
            alerts2 = evaluate_alerts(summary2, self.config)
            codes2 = {a.code for a in alerts2}
            self.assertIn("low_cache_hit", codes2)
            md2 = format_inline_markdown(summary2, alerts2, self.config)
            self.assertIn("🟢 上下文大小 40.0k", md2)
            self.assertIn("🔴 本次token 40.5k (缓存20%)", md2)

    def test_statusline_script(self) -> None:
        payload = {
            "model": {"display_name": "Gemini 4 Neon"},
            "context_window": {"used_percentage": 22.5},
            "total_input_tokens": 18000,
            "total_output_tokens": 1200,
        }
        proc = subprocess.run(
            [sys.executable, str(STATUSLINE_SCRIPT)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertIn("[Gemini 4 Neon]", proc.stdout)
        self.assertIn("ctx 22%", proc.stdout)


if __name__ == "__main__":
    unittest.main()
