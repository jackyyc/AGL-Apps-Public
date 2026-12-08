#!/bin/sh
# BetterMEB 兜底清理入口：manager 被 SIGKILL、安装半途失败或禁用态对账时独立执行
set -u
: "${PLUGIN_DIR:?PLUGIN_DIR 未设置（必须由 BetterMEB Supervisor 提供）}"
exec "$PLUGIN_DIR/bin/manager" cleanup
