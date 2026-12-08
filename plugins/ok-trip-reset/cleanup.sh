#!/bin/sh
set -eu
umask 077
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
exec "$PLUGIN_DIR/bin/ok-trip-reset" --plugin-action=cleanup
