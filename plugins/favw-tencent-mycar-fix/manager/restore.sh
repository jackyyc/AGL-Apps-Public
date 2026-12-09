#!/bin/sh
# Point /data/lge/navi/navicore back at the factory package, wait until the
# factory program runs, then remove the runtime directory this plugin created.
# Idempotent: on an untouched car it reports that nothing had to be restored.
set -eu
umask 022
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
. "$PLUGIN_DIR/manager/common.sh"

verified_target() (
    cd "$1" || exit 1
    for file in navicore.target navicore.target.sha256; do
        [ -f "$file" ] && [ ! -L "$file" ] || exit 1
    done
    sum=$(sha256sum navicore.target) || exit 1
    [ "$sum" = "$(cat navicore.target.sha256)" ] || exit 1
    target=$(cat navicore.target) || exit 1
    [ "$target" = "$STOCK" ] || exit 1
    printf '%s\n' "$target"
)

owned_directory() {
    [ -d "$1" ] && [ "$(readlink -f "$1")" = "$1" ] || return 1
    case "$1" in
        "$DEPLOYED") [ "$(marker_of "$1" 2>/dev/null || :)" = "$MARKER" ] &&
            matches "$1/payload/MXNavi" "$HASH_REPAIR" ;;
        *) return 1 ;;
    esac
}

[ "$(id -u)" = 0 ] || die '需要车机维护权限（root）。'
[ "$(readlink -f "$NAVI_ROOT")" = "$NAVI_ROOT" ] || die '导航数据目录不符。'
[ -x "$STOCK/MXNavi/MXNavi" ] || die '找不到当前固件的原厂导航程序。'
mkdir -m 0700 "$LOCK" 2>/dev/null || die '有安装或恢复操作正在执行。'
tmp=$NAVI_ROOT/.favw-restore-link.$$
cleanup() {
    if [ -L "$tmp" ]; then rm -f "$tmp"; fi
    rmdir "$LOCK" 2>/dev/null || :
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

[ -L "$SELECTOR" ] || die '导航选择路径不是符号链接。'
current=$(link_target)
case "$current" in
    "$STOCK"|"$DEPLOYED") ;;
    *) die "导航链接指向其他目录 $current" ;;
esac
for directory in "$DEPLOYED" "$NAVI_ROOT"/.favw-popup-stage.*; do
    [ -e "$directory" ] || [ -L "$directory" ] || continue
    owned_directory "$directory" || die "无法识别目录归属 $directory"
done

target=$STOCK
if [ -d "$DEPLOYED" ] || [ "$current" = "$DEPLOYED" ]; then
    matches "$STOCK/MXNavi/MXNavi" "$HASH_STOCK" || die '当前原厂文件 SHA-256 与原版 3001.01 不一致。'
    if [ -d "$DEPLOYED" ]; then
        target=$(verified_target "$DEPLOYED") || die '原厂导航链接的备份或 SHA-256 不匹配。'
        say '原厂导航链接备份校验通过。'
    fi
    say '恢复前原厂 SHA-256 校验通过。'
fi

if [ "$current" != "$target" ]; then
    ln -s "$target" "$tmp"
    mv -Tf "$tmp" "$SELECTOR"
fi
if systemctl is-active --quiet "$TIMER.timer"; then systemctl stop "$TIMER.timer"; fi

pid=$(navi_pid)
if [ "$current" != "$STOCK" ] ||
    [ "$(navi_exe "$pid")" != "$STOCK/MXNavi/MXNavi" ] ||
    ! systemctl is-active --quiet naviengine.service; then
    systemctl restart naviengine.service
fi
attempt=0
while [ "$attempt" -lt 20 ]; do
    pid=$(navi_pid)
    if [ "$(navi_exe "$pid")" = "$STOCK/MXNavi/MXNavi" ] &&
        systemctl is-active --quiet naviengine.service; then break; fi
    sleep 1
    attempt=$((attempt + 1))
done
[ "$attempt" -lt 20 ] || die '链接已切回原厂，但导航尚未启动，修复目录已保留供排查。'

for directory in "$DEPLOYED" "$NAVI_ROOT"/.favw-popup-stage.*; do
    [ -e "$directory" ] || [ -L "$directory" ] || continue
    owned_directory "$directory" || die "无法识别目录归属 $directory"
    rm -rf "$directory"
done
say '已恢复原厂导航并清理修复目录。'
say "当前运行文件 $STOCK/MXNavi/MXNavi"
