#!/bin/sh
# Build the patched MXNavi on the car and switch /data/lge/navi/navicore to it.
#
# Exit 0 only when the patched program is the one naviengine.service runs.  Any
# failure restores the factory link and removes the half-built directory.  A
# 95 second systemd timer returns the car to the factory program when the
# patched MXNavi does not come up.
set -eu
umask 022
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
. "$PLUGIN_DIR/manager/common.sh"

[ "$(id -u)" = 0 ] || die '需要车机维护权限（root）。'
[ "$(uname -m)" = aarch64 ] || die '需要 ARM64 车机。'
firmware_ok || die '未匹配到 3001.01 固件。'

if patched_running; then
    say '修正版导航已在运行，无需重复安装。'
    exit 0
fi

matches "$STOCK/MXNavi/MXNavi" "$HASH_STOCK" &&
    matches "$STOCK/MXNavi/libMXProtocol.so" "$HASH_PROTOCOL" &&
    matches "$STOCK/MXNavi/libSDKBusinessIF.so" "$HASH_SDK" ||
    die '3001.01 导航组件校验不符，停止安装。'
for component in MXNavi libMXProtocol.so libSDKBusinessIF.so; do
    require_readonly_mount "$STOCK/MXNavi/$component"
done
[ "$(readlink -f "$NAVI_ROOT")" = "$NAVI_ROOT" ] || die '导航数据目录不符。'
original_target=$(link_target)
[ -L "$SELECTOR" ] && [ "$original_target" = "$STOCK" ] ||
    die '导航选择链接当前未指向原厂包，请先运行恢复程序。'
[ ! -e "$DEPLOYED" ] && [ ! -L "$DEPLOYED" ] || die '已有修复目录，请先运行恢复（cleanup）。'
cmp -s "$STOCK/navi_version" /navi_data/navi_version || die '车机地图版本文件与原厂导航包不一致。'
systemctl is-active --quiet naviengine.service || die '请先启动原厂导航服务。'
old_pid=$(navi_pid)
[ "$old_pid" -gt 0 ] 2>/dev/null && [ "$(navi_exe "$old_pid")" = "$STOCK/MXNavi/MXNavi" ] ||
    die '正在运行的导航程序与原厂路径不符。'

mkdir -m 0700 "$LOCK" 2>/dev/null || die '有安装或恢复操作正在执行。'
stage=
created=0
scheduled=0
complete=0
link=$NAVI_ROOT/.favw-install-link.$$
cleanup() {
    status=$?
    trap - EXIT HUP INT TERM
    set +e
    if [ "$scheduled" = 1 ]; then
        systemctl stop "$TIMER.timer" >/dev/null 2>&1 || :
    fi
    if [ "$complete" = 0 ] && [ "$created" = 1 ]; then
        if [ "$(link_target)" = "$DEPLOYED" ]; then
            if matches "$STOCK/MXNavi/MXNavi" "$HASH_STOCK" &&
                ln -s "$STOCK" "$link" && mv -Tf "$link" "$SELECTOR"; then
                systemctl restart naviengine.service || :
            fi
        fi
        pid=$(navi_pid)
        if [ "$(link_target)" = "$STOCK" ] &&
           [ "$(navi_exe "$pid")" = "$STOCK/MXNavi/MXNavi" ] &&
           [ "$(readlink -f "$DEPLOYED" || :)" = "$DEPLOYED" ] &&
           [ -f "$DEPLOYED/.favw-popup-r1" ]; then
            rm -rf "$DEPLOYED"
        fi
    fi
    if [ -n "$stage" ] && [ "$(readlink -f "$stage" || :)" = "$stage" ]; then
        rm -rf "$stage"
    fi
    rm -f "$LOCK/upx"
    if [ -L "$link" ]; then rm -f "$link"; fi
    rmdir "$LOCK" 2>/dev/null || :
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

stage=$(mktemp -d "$NAVI_ROOT/.favw-popup-stage.XXXXXX")
printf '%s\n' "$MARKER" > "$stage/.favw-popup-r1"
chmod 0755 "$stage"
mkdir -m 0755 "$stage/payload" "$stage/MXNavi"
(
    cd "$stage"
    printf '%s\n' "$original_target" > navicore.target
    sha256sum navicore.target > navicore.target.sha256
)

cp "$PLUGIN_DIR/bin/upx" "$LOCK/upx" || die '无法写入内置解包器。'
matches "$LOCK/upx" "$HASH_UPX" || die '内置解包器校验失败。'
chmod 0700 "$LOCK/upx"
repair=$stage/payload/MXNavi
"$LOCK/upx" -d -o "$repair" "$STOCK/MXNavi/MXNavi"
matches "$repair" "$HASH_UNPACKED" || die '解包文件校验失败。'
# 0x789FAC. Accept manufacturer 4 or 5 in the WeChat branch and keep the
# original branch targets and log calls untouched.
printf '\000\170\037\022\037\020\000\161\340\023\000\124\304\005\000\260\204\240\022\221' |
    dd of="$repair" bs=1 seek=$((PATCH_OFFSET)) conv=notrunc 2>/dev/null
matches "$repair" "$HASH_REPAIR" || die '修正版校验失败。'
chmod 0755 "$repair"
/lib/ld-linux-aarch64.so.1 --verify "$repair"

for source in "$STOCK"/* "$STOCK"/.[!.]* "$STOCK"/..?*; do
    [ -e "$source" ] || [ -L "$source" ] || continue
    name=${source##*/}
    [ "$name" != MXNavi ] || continue
    ln -s "$source" "$stage/$name"
done
for source in "$STOCK/MXNavi"/* "$STOCK/MXNavi"/.[!.]* "$STOCK/MXNavi"/..?*; do
    [ -e "$source" ] || [ -L "$source" ] || continue
    name=${source##*/}
    [ "$name" != MXNavi ] || continue
    ln -s "$source" "$stage/MXNavi/$name"
done

cat > "$stage/MXNavi/MXNavi" <<LAUNCHER
#!/bin/sh
stock=$STOCK/MXNavi
repair=$DEPLOYED/payload/MXNavi
matches() {
    sum=\$(sha256sum "\$1") || return 1
    [ "\${sum%% *}" = "\$2" ]
}
if grep -Fq '$FIRMWARE_MARKER' /usr/bin/bashbug 2>/dev/null &&
    matches "\$stock/MXNavi" $HASH_STOCK &&
    matches "\$stock/libMXProtocol.so" $HASH_PROTOCOL &&
    matches "\$stock/libSDKBusinessIF.so" $HASH_SDK &&
    matches "\$repair" $HASH_REPAIR; then
    exec "\$repair" "\$@"
fi
exec "\$stock/MXNavi" "\$@"
LAUNCHER
chmod 0755 "$stage/MXNavi/MXNavi"
(
    cd "$stage" &&
    [ "$(cat navicore.target)" = "$original_target" ] &&
    sha256sum -c navicore.target.sha256
) || die '原厂导航链接的备份校验失败。'
mv -T "$stage" "$DEPLOYED"
stage=
created=1

systemd-run --quiet --unit="$TIMER" --on-active=95s /bin/sh -c '
    set -eu
    selector=/data/lge/navi/navicore
    [ "$(readlink "$selector" || :)" = /data/lge/navi/favw-3001-tencentmycar-fix ] || exit 0
    stock=/lge/app_ro/navi/naviengine/package/vw/cn
    hash=51225cb0b8400c066df28cccd219df72ffae63d777d5fd12787cd2835acdc72b
    sum=$(sha256sum "$stock/MXNavi/MXNavi")
    [ "${sum%% *}" = "$hash" ] || exit 1
    tmp=/data/lge/navi/.favw-autorestore-link.$$
    ln -s "$stock" "$tmp"
    trap '\''rm -f "$tmp"'\'' EXIT
    mv -Tf "$tmp" "$selector"
    systemctl --no-block restart naviengine.service
'
scheduled=1
systemctl is-active --quiet "$TIMER.timer" || die '自动回退定时器启动失败。'
[ "$(link_target)" = "$STOCK" ] || die '安装期间导航选择链接发生变化。'
ln -s "$DEPLOYED" "$link"
mv -Tf "$link" "$SELECTOR"
systemctl --no-block restart naviengine.service

attempt=0
while [ "$attempt" -lt 38 ]; do
    pid=$(navi_pid)
    if [ -n "$pid" ] && [ "$pid" -gt 0 ] 2>/dev/null && [ "$pid" != "$old_pid" ] &&
        [ "$(navi_exe "$pid")" = "$DEPLOYED/payload/MXNavi" ] &&
        systemctl is-active --quiet naviengine.service &&
        systemctl is-active --quiet vw-hmi.service; then
        sleep 3
        if [ "$(navi_pid)" = "$pid" ] &&
            [ "$(link_target)" = "$DEPLOYED" ] && matches "/proc/$pid/exe" "$HASH_REPAIR"; then
            systemctl stop "$TIMER.timer" >/dev/null 2>&1 || :
            scheduled=0
            complete=1
            say '安装成功，修正版导航已启动。'
            say "修正版 $DEPLOYED/payload/MXNavi"
            say "原厂程序 $STOCK/MXNavi/MXNavi"
            exit 0
        fi
    fi
    sleep 1
    attempt=$((attempt + 1))
done
die '修正版导航未在时限内启动，正在回退原厂。'
