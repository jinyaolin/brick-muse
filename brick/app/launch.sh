#!/bin/sh
# The Muse app in the Brick's main menu: asks brickd to take the screen, and
# returns to the menu when the person leaves it (B).
B=/mnt/UDISK/brick-muse/bin
API=http://127.0.0.1:8377
if ! curl -s -m 3 "$API/status" >/dev/null; then
    "$B/service.sh" start >/dev/null 2>&1
    n=0
    while ! curl -s -m 3 "$API/status" >/dev/null && [ "$n" -lt 10 ]; do
        n=$((n + 1)); sleep 1
    done
fi
curl -s -m 86400 -X POST "$API/ui/run" >/dev/null
