#!/bin/sh
# favw-tencent-mycar-fix shared constants and helpers (POSIX sh, busybox ash on the car).
#
# Stock 3001.01 only builds the WeChat "receive POI" popup when the head unit
# reports manufacturer 4 (SAIC).  FAW ID cars report 5, so the online service
# gets HTTP 201 and the popup submission never happens.  The fix unpacks the
# factory MXNavi with UPX, lets CCellLib_Popup::DealPOISendToCar accept
# manufacturer 4 or 5, and points /data/lge/navi/navicore at a directory that
# carries the patched payload plus links to the untouched factory files.

STOCK=/lge/app_ro/navi/naviengine/package/vw/cn
NAVI_ROOT=/data/lge/navi
SELECTOR="$NAVI_ROOT/navicore"
DEPLOYED="$NAVI_ROOT/favw-3001-tencentmycar-fix"
LOCK=/run/favw-3001-popup-operation
TIMER=favw-3001-tencentmycar-fix-install-restore

# Marker written into the runtime directory so cleanup only ever removes a
# directory this plugin created.
MARKER=favw-3001-tencentmycar-fix-direct-stock

FIRMWARE_MARKER='EVENT_3001.01_251202/build_icas3cn/'
PATCH_OFFSET=0x789fac

HASH_STOCK=51225cb0b8400c066df28cccd219df72ffae63d777d5fd12787cd2835acdc72b
HASH_UNPACKED=c8131447c127b73fcb5dfd519cf8b23a2f5fd569d0c349ec3c2fad04a7fbabb6
HASH_REPAIR=5ca5566dc3eb0231aa8c97970534ebcf515506fe6a0427ff4b43a7bf66b9ecfc
HASH_PROTOCOL=d9865f804b664d6408b458c9ec935925b0ad993da2beb6f5602f12c7fa87f673
HASH_SDK=bbf26f38735bf4bbeb5e4dbfb57bb651833394e3aa376fdca2d59c42a6ff9b73
HASH_UPX=d07ae3136e54eb25c5681e78a3bc206d7858570338dec8e741149f983663b7de

say() { printf 'favw-tencent-mycar-fix: %s\n' "$*"; }
warn() { printf 'favw-tencent-mycar-fix: %s\n' "$*" >&2; }
die() { warn "$*"; exit 1; }

matches() {
    _sum=$(sha256sum "$1" 2>/dev/null) || return 1
    [ "${_sum%% *}" = "$2" ]
}

firmware_ok() {
    grep -Fq "$FIRMWARE_MARKER" /usr/bin/bashbug 2>/dev/null
}

require_readonly_mount() {
    _resolved=$(readlink -f "$1") || die "无法确认原厂组件的实际路径：$1"
    _options=$(findmnt -n -o VFS-OPTIONS -T "$_resolved") ||
        die "无法确认原厂组件的挂载模式：$_resolved"
    case ",$_options," in
        *,ro,*) ;;
        *) die "原厂组件所在分区未以只读方式挂载，已停止安装：$_resolved" ;;
    esac
}

link_target() { readlink "$SELECTOR" 2>/dev/null || :; }

navi_pid() { systemctl show naviengine.service -p MainPID --value 2>/dev/null || :; }

navi_exe() { readlink "/proc/$1/exe" 2>/dev/null || :; }

marker_of() {
    [ -f "$1/.favw-popup-r1" ] && [ ! -L "$1/.favw-popup-r1" ] || return 1
    cat "$1/.favw-popup-r1"
}

# True only when the patched payload is selected and actually running.
patched_running() {
    [ -L "$SELECTOR" ] || return 1
    [ "$(link_target)" = "$DEPLOYED" ] || return 1
    [ "$(marker_of "$DEPLOYED" 2>/dev/null || :)" = "$MARKER" ] || return 1
    matches "$DEPLOYED/payload/MXNavi" "$HASH_REPAIR" || return 1
    _pid=$(navi_pid)
    [ -n "$_pid" ] && [ "$_pid" -gt 0 ] 2>/dev/null || return 1
    [ "$(navi_exe "$_pid")" = "$DEPLOYED/payload/MXNavi" ] || return 1
}
