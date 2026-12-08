#!/bin/sh
# BetterMEB 进程插件入口：生命周期交给 manager
set -u
: "${PLUGIN_DIR:?PLUGIN_DIR 未设置（必须由 BetterMEB Supervisor 提供）}"
exec "$PLUGIN_DIR/bin/manager" serve
