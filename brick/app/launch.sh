#!/bin/sh
# The Muse app in the Brick's main menu.
#
# The interface is a web page now (brickd serves it at /app/), so this runs the
# browser on it. MainUI is already out of the way -- to run an app it leaves this
# script behind and exits, and the loop in runtrimui.sh starts it again once the
# script returns -- so the browser takes the display straight away, with no
# hand-over of its own. Quitting it (SELECT+START) lands back on the menu.
#
# With no browser installed there is still the Brick's own screen, which says so.
B=/mnt/UDISK/brick-muse/bin
API=http://127.0.0.1:8377
BROWSER=/mnt/SDCARD/Apps/WPE/launch.sh
if ! curl -s -m 3 "$API/status" >/dev/null; then
    "$B/service.sh" start >/dev/null 2>&1
    n=0
    while ! curl -s -m 3 "$API/status" >/dev/null && [ "$n" -lt 10 ]; do
        n=$((n + 1)); sleep 1
    done
fi
if [ -x "$BROWSER" ]; then
    exec "$BROWSER" "$API/app/"
fi
curl -s -m 86400 -X POST "$API/ui/run" >/dev/null
