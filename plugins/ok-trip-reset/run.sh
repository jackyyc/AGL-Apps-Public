#!/bin/sh
set -eu
umask 077
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
if [ ! -x /lge/app_ro/bin/rsi-send ]; then
    echo 'ok-trip-reset: factory RSI client is unavailable' >&2
    exit 1
fi
exec "$PLUGIN_DIR/bin/ok-trip-reset" --plugin-action=serve
