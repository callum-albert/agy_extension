# agy_extension

用于存放 **Antigravity CLI (`agy`)** 自定义插件与扩展工具的仓库。

## 已包含扩展

### 1. `tokcost`（Token 与上下文监控插件）

纯 Python 3 标准库实现、零外部依赖，通过 `PostInvocation` Hook 读取本地 `transcript.jsonl` 并在每轮回复下方输出**单行精确统计**（0 Token 注入给模型）：

```text
🟢 上下文大小 42.5k · 🟢 本次token 167.4k (缓存92%)
```

- **上下文大小**：本轮最后一次模型调用的真实 `input_tokens + cache_read_tokens`。正常为 `🟢`，达到阈值（默认 `80k`）变为 `🔴`。
- **本次token (缓存%)**：本轮所有模型调用的真实 `input_tokens + cache_read_tokens + output_tokens` 之和，并附带本轮缓存命中率。高缓存命中下的多步调用（即使总 token 较高）仍为 `🟢`；仅在触发真实异常阈值（新增未缓存输入 `>= 80k`、输出 `>= 15k`、连续调用 `>= 12` 次、上下文单轮暴增 `>= 60k`、或大上下文下缓存命中率 `< 50%`）时变为 `🔴`。
- **自定义底部状态栏脚本**（可选）：`statusline/agy_statusline.py`，可配合 `/statusline` 常驻显示。

### 2. `omp-subagent`（通过 MCP 调用 Oh-My-Pi 作为轻量外包子 Agent）

纯 Python 3 标准库实现、零外部依赖的 stdio MCP Server，将本机 `omp`（Oh-My-Pi）的 `-p` 非交互模式封装为 `delegate_to_omp` 工具，方便在 `agy` 中把简单重复的局部任务委派给 `omp` 内的便宜模型（如 `deepseek/deepseek-flash:high`）：

- 暴露工具：`delegate_to_omp(prompt, model?, cwd?, timeout_seconds?)`
- 内置 `stdin=subprocess.DEVNULL` 防止 MCP stdio 管道阻塞，并自动附带 `[omp_mcp_meta] exit_code=... elapsed_seconds=...` 耗时统计。
- **使用建议**：`agy` MCP 客户端单次调用默认超时为 3 分钟，推荐将 1～2 分钟内可完成的批量/简单小任务分批派给 `omp`。

## 目录结构

```text
.
├── agy-plugin/
│   └── tokcost/            # tokcost 插件本体（plugin.json, hooks.json, config.json, scripts/）
├── mcp/
│   └── omp-subagent/
│       └── omp_mcp_server.py  # 零依赖 Python MCP Server，封装 `omp -p`
├── statusline/
│   └── agy_statusline.py   # 可选底部状态栏脚本
├── tests/
│   ├── test_tokcost.py     # tokcost 单元测试
│   └── test_omp_mcp.py     # omp-subagent MCP 单元测试
├── install.sh              # 一键全局安装脚本
└── README.md
```

## 快速安装

### 安装 `tokcost` 插件

```bash
bash ./install.sh
```

安装脚本会：
1. 将插件复制到 `~/.gemini/config/plugins/tokcost`（对所有项目全局生效）。
2. 若 `~/.gemini/config/tokcost.json` 不存在，自动生成一份可自由编辑的个人配置（后续升级不会覆盖已有配置）。

如需开启底部状态栏（可选），在 `agy` 内执行：

```text
/statusline <仓库路径>/statusline/agy_statusline.py
```

### 注册 `omp-subagent` MCP Server

确保本机已安装并配置好 `omp`（可在终端直接跑通 `omp -p "hi"`），然后执行：

```bash
agy mcp add omp-subagent /usr/bin/python3 <仓库路径>/mcp/omp-subagent/omp_mcp_server.py
```

注册完成后重启 `agy`，即可在对话中直接调用 `delegate_to_omp` 工具。

## 常用配置项（`~/.gemini/config/tokcost.json`）

- `always_show_inline_banner`：是否在每轮结束都展示单行统计（默认 `false`，仅异常/告警时展示；设为 `true` 则每轮结束都展示）
- `alerts.context_warn_tokens`：上下文大小变红阈值（默认 `80000`）
- `alerts.turn_uncached_input_warn`：单轮未命中缓存输入变红阈值（默认 `80000`）
- `alerts.turn_output_warn`：单轮输出变红阈值（默认 `15000`）
- `alerts.turn_invocations_warn`：单轮连续调用次数变红阈值（默认 `12`）
- `alerts.context_spike_warn`：单轮上下文突增变红阈值（默认 `60000`）
- `alerts.low_cache_hit_min_context`：触发低缓存命中率检测的最小上下文（默认 `30000`）
- `alerts.low_cache_hit_warn_pct`：低缓存命中率变红阈值（默认 `50.0`）

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```
