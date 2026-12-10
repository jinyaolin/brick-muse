#!/bin/sh
# Open Bluetooth setup so the Muse app can pair this Brick.
# Usage: pair.sh [--timeout SECONDS] [--force]
#
# Our BLE server (ble_server.py) serves the phone itself, so bluetoothd must be
# out of the way while setup is open. Afterwards Bluetooth goes back to how it
# was: bluetoothd restarted if it had been running, the chip off if it was off.
BM=/mnt/UDISK/brick-muse
trap : INT     # a cancel (Ctrl-C, or B on the Brick) stops the setup below; Bluetooth is still put back
had_daemon=0
if pgrep bluetoothd >/dev/null; then
    had_daemon=1
    killall bluealsa 2>/dev/null
    /etc/bluetooth/bluetoothd stop
    sleep 1
fi
chip="$("$BM/bin/bt_up.sh")" || exit 1

"$BM/bin/musegadget" pair "$@"
status=$?

if [ "$had_daemon" = 1 ]; then
    /etc/bluetooth/bluetoothd start
elif [ "$chip" = started ]; then
    hciconfig hci0 down 2>/dev/null
    /etc/init.d/hciattach stop >/dev/null 2>&1
    echo 0 > /sys/class/rfkill/rfkill0/state
fi
exit $status
