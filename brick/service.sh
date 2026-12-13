#!/bin/sh
# The Muse services on the Brick. Tina Linux has no systemd, so this is a
# small supervisor of its own: it keeps two programs alive,
#   brickd      the Brick's local API and the Muse screen
#   musegadget  the connection to Muse (only once the Brick is paired)
#   guard       the safety net that restores a working version (guard.sh)
#   stayon      keeps the Brick awake and online with its screen off (stayon.sh)
# Usage: service.sh start|stop|restart|restart-muse|restart-link|status|log [lines]
# restart-muse leaves the guard running (it is what the guard itself calls).
# restart-link starts only the connection to Muse again: the screen stays as it is.
BM=/mnt/UDISK/brick-muse
RUN=/tmp/musegadget
LOG="$BM/log/musegadget.log"
PY="$BM/python/bin/python3"

running() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

# supervise NAME COMMAND...: run COMMAND again whenever it exits.
supervise() {
    name=$1; shift
    if running "$name"; then echo "$name: already running"; return 0; fi
    (
        trap 'kill "$child" 2>/dev/null; exit 0' TERM INT
        while :; do
            "$@" >> "$LOG" 2>&1 &
            child=$!
            wait "$child"
            rc=$?
            echo "$(date '+%F %T') $name exited ($rc)" >> "$LOG"
            # 78: the certificate store needs fixing; restarting won't help.
            [ "$rc" = 78 ] && exit 78
            sleep 5
        done
    ) < /dev/null > /dev/null 2>&1 &
    echo $! > "$RUN/$name.pid"
    echo "$name: started"
}

start() {
    . "$BM/env.sh"
    mkdir -p "$RUN" "$BM/log"
    # Brick Pro kernel workaround; "boot" also keeps any crash record (see tune.sh).
    [ "$1" = muse ] || /bin/sh "$BM/bin/tune.sh" boot
    # Keep the log from growing without bound: start over past 1 MB.
    [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 1048576 ] && mv "$LOG" "$LOG.1"
    supervise brickd "$PY" "$BM/brickd.py"
    if [ -f "$BM/state/pairing.json" ]; then
        supervise musegadget "$PY" "$BM/muse_service.py" run
    else
        echo "musegadget: not paired yet (run $BM/bin/pair.sh)"
    fi
    [ "$1" = muse ] || supervise guard /bin/sh "$BM/bin/guard.sh"
    [ "$1" = muse ] || supervise stayon /bin/sh "$BM/bin/stayon.sh"
}

stop() {
    for name in musegadget brickd $([ "$1" = muse ] || echo guard stayon); do
        if running "$name"; then kill "$(cat "$RUN/$name.pid")"; fi
        rm -f "$RUN/$name.pid"
    done
    sleep 1
    echo "stopped"
}

case "${1:-status}" in
    start) start ;;
    stop) stop ;;
    restart) stop; start ;;
    restart-muse) stop muse; start muse ;;
    restart-link)
        [ -f "$BM/state/pairing.json" ] || { echo "musegadget: not paired yet"; exit 0; }
        . "$BM/env.sh"
        mkdir -p "$RUN" "$BM/log"
        if running musegadget; then kill "$(cat "$RUN/musegadget.pid")"; fi
        rm -f "$RUN/musegadget.pid"
        sleep 1
        supervise musegadget "$PY" "$BM/muse_service.py" run ;;
    status)
        for name in brickd musegadget guard stayon; do
            if running "$name"; then echo "$name: running"; else echo "$name: not running"; fi
        done ;;
    log) tail -n "${2:-40}" "$LOG" ;;
    *) echo "usage: $0 start|stop|restart|restart-muse|restart-link|status|log" >&2; exit 2 ;;
esac
