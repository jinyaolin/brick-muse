#!/bin/sh
# The Brick's safety net: brings Muse's connection back if a change broke it
# in a way self_update.sh could not see (it broke later, or the installed
# files were edited directly). Run by service.sh, checks once a minute.
#
# While the internet is reachable but the services are not healthy:
#   after 5 minutes   restart the services
#   after 12 minutes  install the owner's original version (factory/), once per boot
# Healthy means brickd answers and musegadget's newest log line about its
# session says it is registered with Muse. Nothing is done while the Brick is
# unpaired, offline, in a call or in the middle of a self-update.
#
# Nor while Muse's own side is what is down: "unreachable" (HTTP 502) on
# connecting means the Muse's machine is asleep or starting, which no restart
# here can change (the log of 12 and 13 December 2026: four restarts and one
# reinstall, each closing the screen, none of them shortening the wait).
# musegadget keeps trying by itself, and asks the API to wake the machine
# (POST /vm/wake); the server does not accept device tokens for that yet, so
# that wake is refused for now and only the Muse app wakes it.
# And when only the connection is stuck, only the connection is started again.
BM=/mnt/UDISK/brick-muse
LOG="$BM/log/musegadget.log"
bad=0
waiting=0
note() { echo "$(date '+%F %T') guard: $*" >>"$LOG"; }

healthy() {
    curl -s -m 3 http://127.0.0.1:8377/status >/dev/null 2>&1 || return 1
    [ "$(tail -n 400 "$LOG" 2>/dev/null \
        | grep -E "registered with the Muse|session ended|session failed|musegadget exited|reconnecting in" \
        | tail -n 1 | grep -c "registered with the Muse")" = 1 ]
}

their_side() {
    # (any of the last few tries: a 502 is often followed by a failed name lookup)
    # musegadget calls a VM the edge can't reach "unreachable"; older versions let the
    # 502 through as "session failed". Both say the same: their side, not ours.
    tail -n 400 "$LOG" 2>/dev/null \
        | grep -E "registered with the Muse|session failed|session ended: unreachable|could not reach the VM" \
        | tail -n 8 \
        | awk '/registered with the Muse/ { seen = 0 }
               /HTTP 50[234]|unreachable/ { seen = 1 }
               END { exit !seen }'
}

busy() {
    curl -s -m 3 http://127.0.0.1:8377/status 2>/dev/null | grep -q '"voice_call": "[^i]' && return 0
    # A self-update holds this lock while it works.
    ! flock -n "$BM/state/self_update.lock" true 2>/dev/null
}

sleep 120       # give a fresh boot time to get on Wi-Fi
while :; do
    sleep 60
    [ -f "$BM/state/pairing.json" ] || continue
    if busy; then bad=0; continue; fi
    if healthy; then bad=0; continue; fi
    ping -c 1 -W 3 api.muse.ai >/dev/null 2>&1 || { bad=0; continue; }
    if their_side; then
        [ "$waiting" = 1 ] || note "Muse's machine is not up (HTTP 502): waiting for it, nothing to mend here"
        waiting=1; bad=0; continue
    fi
    waiting=0
    bad=$((bad + 1))
    if [ "$bad" = 5 ] && curl -s -m 3 http://127.0.0.1:8377/status >/dev/null 2>&1; then
        note "Muse has been unreachable for 5 minutes with the internet up; starting the connection again"
        "$BM/bin/service.sh" restart-link >/dev/null 2>&1
    elif [ "$bad" = 5 ]; then
        note "Muse has been unreachable for 5 minutes with the internet up; restarting the services"
        "$BM/bin/service.sh" restart-muse >/dev/null 2>&1
    elif [ "$bad" -ge 12 ] && [ ! -f /tmp/musegadget/guard-restored ]; then
        mkdir -p /tmp/musegadget && touch /tmp/musegadget/guard-restored
        note "still unreachable after 12 minutes; installing the owner's original version"
        "$BM/bin/self_update.sh" restore-factory "guard: Muse unreachable for 12 minutes with the internet up"
        note "restore-factory finished: $(cat "$BM/state/self_update.json" 2>/dev/null)"
        bad=0
    fi
done
