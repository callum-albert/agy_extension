#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_SRC="$REPO_DIR/agy-plugin/tokcost"
GLOBAL_PLUGINS_DIR="$HOME/.gemini/config/plugins"
PLUGIN_DST="$GLOBAL_PLUGINS_DIR/tokcost"
USER_CONFIG="$HOME/.gemini/config/tokcost.json"
STATUSLINE_SCRIPT="$REPO_DIR/statusline/agy_statusline.py"

chmod +x "$PLUGIN_SRC/scripts/post_invocation.py" "$STATUSLINE_SCRIPT"

mkdir -p "$GLOBAL_PLUGINS_DIR"
rm -rf "$PLUGIN_DST"
cp -R "$PLUGIN_SRC" "$PLUGIN_DST"
chmod +x "$PLUGIN_DST/scripts/post_invocation.py"

if [ ! -f "$USER_CONFIG" ]; then
  cp "$PLUGIN_SRC/config.json" "$USER_CONFIG"
  echo "✅ 已生成个人配置文件：$USER_CONFIG"
else
  echo "ℹ️ 保留已有个人配置：$USER_CONFIG"
fi

echo "✅ 已全局安装 agy 插件到：$PLUGIN_DST"
echo ""
echo "接下来："
echo "1. 重启或新开一个 agy 会话，每轮对话结束会自动展示 Token 统计与异常提醒。"
echo "2. 如需底部状态栏常驻展示，在 agy 内执行："
echo "   /statusline $STATUSLINE_SCRIPT"
