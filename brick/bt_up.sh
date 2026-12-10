#!/bin/sh
# Power up the Brick's Bluetooth chip (XR829 on ttyS1) the way the stock UI
# does, without bluetoothd. Safe to run again. Prints "started" if it had to
# bring the chip up, "already" if it was up.
if [ -d /sys/class/bluetooth/hci0 ]; then
    hciconfig hci0 up
    echo already
    exit 0
fi
echo 0 > /sys/class/rfkill/rfkill0/state; sleep 1
echo 1 > /sys/class/rfkill/rfkill0/state; sleep 1
/etc/init.d/hciattach start >/dev/null 2>&1
n=0
while [ ! -d /sys/class/bluetooth/hci0 ]; do
    n=$((n + 1))
    [ "$n" -gt 15 ] && { echo "Bluetooth did not come up (no hci0)" >&2; exit 1; }
    sleep 1
done
sleep 1
hciconfig hci0 up
echo started
