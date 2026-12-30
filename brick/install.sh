#!/bin/sh
# Runs on the Brick, from the staged copy of brick/. Installs our layer over
# the Python and SDK that bootstrap.sh put in place.
set -e
BM=/mnt/UDISK/brick-muse
HERE="$(cd "$(dirname "$0")" && pwd)"
SITE="$BM/python/lib/python3.12/site-packages"
[ -d "$SITE/musegadget" ] || { echo "musegadget is not installed; run bootstrap.sh first" >&2; exit 1; }
mkdir -p "$BM/state" "$BM/commands.d" "$BM/bin"
chmod 700 "$BM/state"
cp "$HERE/env.sh" "$BM/env.sh"
cp "$HERE/musegadget" "$BM/bin/musegadget"
for f in bt_up.sh pair.sh service.sh set_token.sh self_update.sh guard.sh stayon.sh tune.sh; do
    cp "$HERE/$f" "$BM/bin/$f"
done
chmod 755 "$BM"/bin/*
# Start the service at boot: the stock boot script runs /mnt/SDCARD/System/starts/*.sh.
mkdir -p /mnt/SDCARD/System/starts
cp "$HERE/boot.sh" /mnt/SDCARD/System/starts/brick-muse.sh
# Work around the kernel's bogus clock resolution (see the file).
cp "$HERE/sitecustomize.py" "$SITE/sitecustomize.py"
# Our own BLE server replaces upstream's, which needs bluetoothd's GATT manager.
cp "$HERE/ble_server.py" "$SITE/musegadget/ble_server.py"
# The local API, the Muse commands and the device guide.
cp "$HERE/office.py" "$HERE/floating_2048.py" "$HERE/viewer.py" "$HERE/doctext.py" "$HERE/i18n.py" "$HERE/brickd.py" "$HERE/brick_cmd.py" "$HERE/muse_service.py" "$HERE/muse_call.py" "$HERE/tv_player.py" "$HERE/tv_resolver.py" "$HERE/guide.md" \
    "$HERE/selftest.py" "$HERE/protected_paths.txt" "$BM/"
rm -rf "$BM/lang" && mkdir -p "$BM/lang" && cp "$HERE"/lang/*.json "$BM/lang/"
# The Muse screen as a page, served at /app/ (brickd: UI_DIR)
rm -rf "$BM/web" && mkdir -p "$BM/web" && cp -R "$HERE"/web/. "$BM/web/"
rm -rf "$BM/selftests" && mkdir -p "$BM/selftests" && cp "$HERE"/selftests/*.json "$BM/selftests/"
chmod 755 "$BM/brick_cmd.py"
# musegadget only loads commands from a root-owned directory nobody else can write.
rm -f "$BM"/commands.d/brick.*.json
cp "$HERE"/commands.d/*.json "$BM/commands.d/"
chmod 755 "$BM/commands.d"
chmod 644 "$BM"/commands.d/*.json
# The Muse app in the main menu.
mkdir -p /mnt/SDCARD/Apps/Muse
cp "$HERE"/app/* /mnt/SDCARD/Apps/Muse/
# An owner's deploy (OWNER_DEPLOY=1, set by deploy.sh) also becomes Muse's
# working copy (src), the installed baseline (base) and the version the Brick
# falls back to (factory). See self_update.sh.
if [ "${OWNER_DEPLOY:-0}" = 1 ]; then
    for tree in src base factory; do
        rm -rf "$BM/$tree.new" && mkdir -p "$BM/$tree.new" && cp -a "$HERE/." "$BM/$tree.new/" \
            && rm -rf "$BM/$tree" && mv "$BM/$tree.new" "$BM/$tree"
    done
    rm -f "$BM/state/muse_changed"
fi
# Pick up the new code, but not under someone who is using the Muse screen or
# is in a call: restarting closes both. FORCE=1 restarts anyway.
# (|| true: with set -e, a brickd that is down must not stop the install here.)
busy="$(curl -s -m 3 http://127.0.0.1:8377/status 2>/dev/null || true)"
if [ "${FORCE:-0}" != 1 ] && echo "$busy" | grep -q '"muse_screen_open": true\|"voice_call": "[^i]\|"background_tasks": \[{'; then
    echo "NOT restarted: the Muse screen is open or a call is running."
    echo "Run $BM/bin/service.sh restart when it is free (or deploy with RESTART=1)."
else
    "$BM/bin/service.sh" restart
fi
echo "installed"
