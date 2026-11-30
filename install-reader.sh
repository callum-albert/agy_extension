#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_SRC="$REPO_DIR/agy-plugin/agy-reader"
GLOBAL_PLUGINS_DIR="$HOME/.gemini/config/plugins"
PLUGIN_DST="$GLOBAL_PLUGINS_DIR/agy-reader"
BIN_SRC="$REPO_DIR/bin"
BIN_DST="$HOME/.local/bin"

mkdir -p "$GLOBAL_PLUGINS_DIR" "$BIN_DST"
rm -rf "$PLUGIN_DST"
cp -R "$PLUGIN_SRC" "$PLUGIN_DST"
chmod +x "$PLUGIN_DST/scripts/push_turn.py" "$PLUGIN_DST/scripts/server.py" "$PLUGIN_DST/scripts/agy_live.py"

cp "$BIN_SRC/agy-reader" "$BIN_DST/agy-reader"
cp "$BIN_SRC/agy-live" "$BIN_DST/agy-live"
chmod +x "$BIN_DST/agy-reader" "$BIN_DST/agy-live"

echo "✅ 已全局安装 agy-reader 插件到：$PLUGIN_DST"
echo "✅ 已安装快捷命令到：$BIN_DST/agy-reader 与 $BIN_DST/agy-live"
echo ""
echo "接下来："
echo "1. 终端里用 agy-live 启动 agy（支持所有原版参数，1x 正常消耗）。"
echo "2. 另开终端运行 agy-reader 启动并打开伴侣阅读窗（http://127.0.0.1:18765）。"
