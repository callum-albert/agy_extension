#!/usr/bin/env python3
"""Unit tests for agy-reader transcript parsing and image upload helpers."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "agy-plugin" / "agy-reader" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import server  # noqa: E402


class TestAgyReader(unittest.TestCase):
    def test_parse_transcript_extracts_user_images_and_assistant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp) / "transcript.jsonl"
            lines = [
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "created_at": "2026-12-01T00:00:00Z",
                        "content": (
                            "<USER_REQUEST>\n解释一下 Attention 公式\n</USER_REQUEST>\n"
                            "<ADDITIONAL_METADATA>\nThe user has uploaded 1 image(s):\n"
                            "- /tmp/sample.png\n</ADDITIONAL_METADATA>"
                        ),
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-01T00:00:05Z",
                        "model": "gemini-4-neon-medium",
                        "content": "",
                        "tool_calls": [{"name": "read_file"}],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "step_index": 2,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-01T00:00:10Z",
                        "model": "gemini-4-neon-medium",
                        "content": "公式如下：$$\\text{Attention}(Q,K,V)$$",
                    },
                    ensure_ascii=False,
                ),
            ]
            tp.write_text("\n".join(lines) + "\n", encoding="utf-8")

            turns = server._parse_transcript(tp)
            self.assertEqual(len(turns), 2)
            self.assertEqual(turns[0]["role"], "user")
            self.assertEqual(turns[0]["markdown"], "解释一下 Attention 公式")
            self.assertEqual(turns[0]["images"], ["/tmp/sample.png"])
            self.assertEqual(turns[1]["role"], "assistant")
            self.assertIn("Attention", turns[1]["markdown"])

    def test_save_uploaded_image_rejects_invalid_data_url(self) -> None:
        path, err = server._save_uploaded_image("not-a-data-url")
        self.assertIsNone(path)
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
