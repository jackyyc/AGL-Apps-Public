#!/bin/sh
# favw-tencent-mycar-fix manager (POSIX sh, runs with busybox ash on the car).
#
# serve    make sure the patched MXNavi is installed and selected, write
#          $PLUGIN_TMP_DIR/ready once naviengine really runs it, then supervise.
#          On TERM/INT the factory navigation is restored and the plugin exits.
# cleanup  restore the factory navigation independently of the manager and write
#          CLEAN / FAILED: ... to $PLUGIN_TMP_DIR/cleanup.status. Idempotent.
#
# The plugin is a persistent change to the navigation package, not a background
# service: "running" means "the patched navigation is the one running", and
# stopping the plugin is the documented rollback.
set -u
umask 077
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
. "$PLUGIN_DIR/manager/common.sh"

DATA=${PLUGIN_DATA_DIR:-/data/local/favw-tencent-mycar-fix}
TMP=${PLUGIN_TMP_DIR:-/tmp/favw-tencent-mycar-fix}
LOG="$DATA/manager.log"

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S' 2>/dev/null || echo '-')" "$*" >> "$LOG" 2>/dev/null || :
}

run_install() {
    if /bin/sh "$PLUGIN_DIR/manager/install.sh" 2>&1; then
        return 0
    fi
    return 1
}

run_restore() {
    /bin/sh "$PLUGIN_DIR/manager/restore.sh" 2>&1
}

on_signal() {
    trap - TERM INT HUP
    rm -f "$TMP/ready"
    say '收到停止信号，恢复原厂导航。'
    if run_restore; then
        say '已恢复原厂导航。'
        exit 0
    fi
    warn '恢复未完成，cleanup.sh 将再次尝试。'
    exit 1
}

serve() {
    mkdir -p "$DATA" "$TMP" 2>/dev/null || :
    log 'serve: start'
    rm -f "$TMP/ready"
    trap on_signal TERM INT HUP
    if patched_running; then
        say '修正版导航已在运行。'
    else
        say '正在安装腾讯我的车定位弹窗修复。'
        if ! run_install; then
            log 'serve: install failed'
            exit 1
        fi
    fi
    printf 'READY\n' > "$TMP/ready"
    log 'serve: ready'
    say '就绪：微信发送地点时车机应弹窗。'
    failures=0
    while :; do
        sleep 10
        patched_running && continue
        failures=$((failures + 1))
        rm -f "$TMP/ready"
        log "serve: patched navigation is gone (attempt $failures)"
        if [ "$failures" -gt 3 ]; then
            warn '修正版导航反复失效，停止插件。'
            exit 1
        fi
        say '修正版导航已不在运行，重新安装。'
        if ! run_install; then
            log 'serve: reinstall failed'
            exit 1
        fi
        printf 'READY\n' > "$TMP/ready"
    done
}

cleanup_plugin() {
    mkdir -p "$DATA" "$TMP" 2>/dev/null || :
    rm -f "$TMP/ready"
    log 'cleanup: start'
    if run_restore; then
        log 'cleanup: CLEAN'
        printf 'CLEAN\n' > "$TMP/cleanup.status"
        return 0
    fi
    log 'cleanup: FAILED'
    printf 'FAILED: 原厂导航未确认恢复\n' > "$TMP/cleanup.status"
    return 1
}

case "${1:-}" in
    serve)
        serve
        ;;
    cleanup)
        cleanup_plugin
        ;;
    *)
        echo "usage: manager.sh serve|cleanup" >&2
        exit 2
        ;;
esac
