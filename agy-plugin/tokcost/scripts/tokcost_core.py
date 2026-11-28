#!/usr/bin/env python3
"""Core token usage, 5h quota estimation, and anomaly detection for Antigravity CLI."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
USER_CONFIG_PATH = Path.home() / ".gemini" / "config" / "tokcost.json"


@dataclass
class TokenBucket:
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    invocations: int = 0
    tool_calls: int = 0
    effective_tokens: float = 0.0
    cost_usd: float = 0.0
    quota_5h_pct: float = 0.0

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.output_tokens

    @property
    def cache_hit_rate(self) -> float:
        denom = self.input_tokens + self.cache_read_tokens
        if denom <= 0:
            return 0.0
        return (self.cache_read_tokens / denom) * 100.0


@dataclass
class TranscriptSummary:
    turn: TokenBucket = field(default_factory=TokenBucket)
    session: TokenBucket = field(default_factory=TokenBucket)
    turn_count: int = 0
    latest_context_tokens: int = 0
    prev_turn_context_tokens: int = 0
    latest_model: str = ""
    last_planner_has_tool_calls: bool = False
    has_planner_response: bool = False


@dataclass
class AlertItem:
    level: str  # "critical" or "warn"
    code: str
    message: str


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def load_config(
    default_path: Path = DEFAULT_CONFIG_PATH,
    user_path: Path | None = USER_CONFIG_PATH,
) -> dict[str, Any]:
    config: dict[str, Any] = {}
    if default_path.is_file():
        with default_path.open("r", encoding="utf-8") as f:
            config = json.load(f)
    if user_path:
        try:
            if user_path.is_file():
                with user_path.open("r", encoding="utf-8") as f:
                    user_cfg = json.load(f)
                if isinstance(user_cfg, dict):
                    config = _deep_merge(config, user_cfg)
        except Exception:
            pass
    return config


def match_model_profile(model_name: str, config: dict[str, Any]) -> dict[str, Any]:
    models = config.get("models", {})
    default_profile = models.get(
        "default",
        {
            "input_per_1m_usd": 1.5,
            "cache_read_per_1m_usd": 0.15,
            "output_per_1m_usd": 10.0,
            "cache_weight": 0.1,
            "output_weight": 5.0,
            "quota_5h_effective_tokens": 2000000,
        },
    )
    lower = (model_name or "").lower()
    for key, profile in models.items():
        if key == "default":
            continue
        if key.lower() in lower:
            return profile
    return default_profile


def _accumulate_step(
    bucket: TokenBucket,
    input_tokens: int,
    cache_read_tokens: int,
    output_tokens: int,
    tool_calls_count: int,
    profile: dict[str, Any],
) -> None:
    bucket.input_tokens += input_tokens
    bucket.cache_read_tokens += cache_read_tokens
    bucket.output_tokens += output_tokens
    bucket.invocations += 1
    bucket.tool_calls += tool_calls_count

    cache_weight = float(profile.get("cache_weight", 0.1))
    output_weight = float(profile.get("output_weight", 5.0))
    eff = input_tokens + cache_read_tokens * cache_weight + output_tokens * output_weight
    bucket.effective_tokens += eff

    cost = (
        (input_tokens / 1_000_000.0) * float(profile.get("input_per_1m_usd", 1.5))
        + (cache_read_tokens / 1_000_000.0) * float(profile.get("cache_read_per_1m_usd", 0.15))
        + (output_tokens / 1_000_000.0) * float(profile.get("output_per_1m_usd", 10.0))
    )
    bucket.cost_usd += cost

    quota_budget = float(profile.get("quota_5h_effective_tokens", 2_000_000))
    if quota_budget > 0:
        bucket.quota_5h_pct += (eff / quota_budget) * 100.0


def parse_transcript(transcript_path: str | Path, config: dict[str, Any]) -> TranscriptSummary:
    summary = TranscriptSummary()
    path = Path(transcript_path)
    if not path.is_file():
        return summary

    current_turn = TokenBucket()
    current_turn_last_ctx = 0
    prev_turn_last_ctx = 0
    seen_any_user_input = False

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            step_type = entry.get("type", "")
            if step_type == "USER_INPUT":
                if seen_any_user_input and current_turn_last_ctx > 0:
                    prev_turn_last_ctx = current_turn_last_ctx
                seen_any_user_input = True
                summary.turn_count += 1
                current_turn = TokenBucket()
                continue

            if step_type == "PLANNER_RESPONSE":
                input_tokens = int(entry.get("input_tokens") or 0)
                cache_read_tokens = int(entry.get("cache_read_tokens") or 0)
                output_tokens = int(entry.get("output_tokens") or 0)
                model_name = str(entry.get("model") or "")
                tool_calls = entry.get("tool_calls")
                tool_calls_count = len(tool_calls) if isinstance(tool_calls, list) else 0

                profile = match_model_profile(model_name, config)
                _accumulate_step(
                    summary.session,
                    input_tokens,
                    cache_read_tokens,
                    output_tokens,
                    tool_calls_count,
                    profile,
                )
                _accumulate_step(
                    current_turn,
                    input_tokens,
                    cache_read_tokens,
                    output_tokens,
                    tool_calls_count,
                    profile,
                )

                current_turn_last_ctx = input_tokens + cache_read_tokens
                summary.latest_context_tokens = current_turn_last_ctx
                summary.latest_model = model_name
                summary.last_planner_has_tool_calls = tool_calls_count > 0
                summary.has_planner_response = True

    summary.turn = current_turn
    summary.prev_turn_context_tokens = prev_turn_last_ctx
    if summary.turn_count == 0 and summary.has_planner_response:
        summary.turn_count = 1
    return summary


def evaluate_alerts(summary: TranscriptSummary, config: dict[str, Any]) -> list[AlertItem]:
    alerts_cfg = config.get("alerts", {})
    alerts: list[AlertItem] = []

    ctx = summary.latest_context_tokens
    ctx_crit = int(alerts_cfg.get("context_critical_tokens", 160_000))
    ctx_warn = int(alerts_cfg.get("context_warn_tokens", 120_000))

    if ctx >= ctx_crit:
        alerts.append(
            AlertItem(
                level="critical",
                code="context_critical",
                message=(
                    f"当前上下文已达警戒线 (`{format_tokens(ctx)}`)，推理质量可能下降且每次调用都在重传大上下文。"
                    "建议立即执行 `/compact` 压缩，或新开会话。"
                ),
            )
        )
    elif ctx >= ctx_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="context_warn",
                message=(
                    f"当前上下文偏长 (`{format_tokens(ctx)}`)，如果准备切换子任务，建议先执行 `/compact` 或新开会话。"
                ),
            )
        )

    if summary.prev_turn_context_tokens > 0:
        ctx_delta = ctx - summary.prev_turn_context_tokens
        spike_warn = int(alerts_cfg.get("context_spike_warn", 60_000))
        if ctx_delta >= spike_warn:
            alerts.append(
                AlertItem(
                    level="warn",
                    code="context_spike",
                    message=(
                        f"本轮上下文暴增 `+{format_tokens(ctx_delta)}`，"
                        "请检查是否不小心读入了大日志、大 JSON 或构建产物。"
                    ),
                )
            )

    low_cache_min_ctx = int(alerts_cfg.get("low_cache_hit_min_context", 30_000))
    low_cache_warn_pct = float(alerts_cfg.get("low_cache_hit_warn_pct", 50.0))
    if (
        ctx >= low_cache_min_ctx
        and (summary.turn_count > 1 or summary.turn.invocations > 1)
        and summary.turn.total_input_tokens > 0
        and summary.turn.cache_hit_rate < low_cache_warn_pct
    ):
        alerts.append(
            AlertItem(
                level="warn",
                code="low_cache_hit",
                message=(
                    f"本轮缓存命中率偏低 ({summary.turn.cache_hit_rate:.0f}%)，"
                    "可能发生了缓存过期或前缀变化。"
                ),
            )
        )

    uncached_warn = int(alerts_cfg.get("turn_uncached_input_warn", 80_000))
    if summary.turn.input_tokens >= uncached_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="turn_uncached_input",
                message=(
                    f"本轮新增未命中输入异常偏大 (`{format_tokens(summary.turn.input_tokens)}`)，"
                    "可能是读入了大段文件内容或缓存失效。"
                ),
            )
        )

    output_warn = int(alerts_cfg.get("turn_output_warn", 15_000))
    if summary.turn.output_tokens >= output_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="turn_output",
                message=f"本轮输出偏大 (`{format_tokens(summary.turn.output_tokens)}`)。",
            )
        )

    inv_warn = int(alerts_cfg.get("turn_invocations_warn", 12))
    if summary.turn.invocations >= inv_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="turn_invocations",
                message=(
                    f"本轮连续调用模型 `{summary.turn.invocations}` 次（工具调用 `{summary.turn.tool_calls}` 次），"
                    "注意检查是否陷入重复试错循环。"
                ),
            )
        )

    turn_q_warn = float(alerts_cfg.get("turn_quota_5h_warn_pct", 5.0))
    if summary.turn.quota_5h_pct >= turn_q_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="turn_quota_5h",
                message=(
                    f"本轮估算消耗约占 5h 限额的 `~{summary.turn.quota_5h_pct:.1f}%`，单轮开销较高。"
                ),
            )
        )

    sess_q_warn = float(alerts_cfg.get("session_quota_5h_warn_pct", 30.0))
    if summary.session.quota_5h_pct >= sess_q_warn:
        alerts.append(
            AlertItem(
                level="warn",
                code="session_quota_5h",
                message=(
                    f"当前会话累计估算已占 5h 限额 `~{summary.session.quota_5h_pct:.1f}%`，"
                    "可用 `/usage` 核对实际余量。"
                ),
            )
        )

    return alerts


def format_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def format_cost(cost_usd: float, config: dict[str, Any]) -> str:
    symbol = str(config.get("currency_symbol", "¥"))
    rate = float(config.get("usd_to_currency", 7.25))
    val = cost_usd * rate
    if val < 0.01:
        return f"≈ {symbol}{val:.4f}"
    return f"≈ {symbol}{val:.2f}"


def context_status_badge(ctx_tokens: int, config: dict[str, Any]) -> str:
    alerts_cfg = config.get("alerts", {})
    ctx_crit = int(alerts_cfg.get("context_critical_tokens", 160_000))
    ctx_warn = int(alerts_cfg.get("context_warn_tokens", 120_000))
    if ctx_tokens >= ctx_crit:
        return "🔴 过长"
    if ctx_tokens >= ctx_warn:
        return "🟡 偏长"
    return "🟢 正常"


def is_context_high(ctx_tokens: int, config: dict[str, Any]) -> bool:
    alerts_cfg = config.get("alerts", {})
    ctx_warn = int(alerts_cfg.get("context_warn_tokens", 120_000))
    return ctx_tokens >= ctx_warn


def is_turn_abnormal(alerts: list[AlertItem]) -> bool:
    turn_codes = {
        "context_spike",
        "turn_uncached_input",
        "turn_output",
        "turn_invocations",
        "low_cache_hit",
    }
    return any(item.code in turn_codes for item in alerts)


def format_inline_markdown(
    summary: TranscriptSummary,
    alerts: list[AlertItem],
    config: dict[str, Any],
    mid_turn: bool = False,
) -> str:
    del mid_turn
    t = summary.turn

    ctx_dot = "🔴" if is_context_high(summary.latest_context_tokens, config) else "🟢"
    turn_dot = "🔴" if is_turn_abnormal(alerts) else "🟢"
    cache_pct = int(round(t.cache_hit_rate))

    return (
        f"{ctx_dot} 上下文大小 {format_tokens(summary.latest_context_tokens)} · "
        f"{turn_dot} 本次token {format_tokens(t.total_tokens)} (缓存{cache_pct}%)"
    )


def find_transcript_for_conversation(conversation_id: str) -> Path | None:
    if not conversation_id:
        return None
    candidate = (
        Path.home()
        / ".gemini"
        / "antigravity-cli"
        / "brain"
        / conversation_id
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    if candidate.is_file():
        return candidate
    return None
