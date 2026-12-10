#!/bin/sh
# Work around the Brick Pro's Wi-Fi kernel panic (stock kernel 4.9.191).
#
# trimui_inputd reads the analog sticks over I2C bus 3 about 500 times a
# second, which makes 1000+ interrupts a second, and by default the same CPU
# (0) also serves the Wi-Fi card's interrupts. Under Wi-Fi load, above all
# while Wi-Fi starts, an I2C transfer times out and a late interrupt then
# makes sunxi_i2c_handler dereference a NULL pointer: kernel panic, reboot.
# This Brick has done exactly that (its pstore held the trace, 2026-12-09
# 09:21 and 2026-09-11). Upstream: trimui/firmware_brickpro issue 4; the
# workaround and its measurements: diapolon/mosaik_cfw issue 1 (6 freezes in
# 189 Wi-Fi starts stock, 1 in 156 with the interrupts on separate CPUs, 0 in
# 700 with trimui_inputd also paused while Wi-Fi starts).
#
#   tune.sh        put the interrupts on separate CPUs and quieten the console
#   tune.sh boot   the same, and first keep a copy of any crash the kernel saved
#
# Safe to run again at any time; stayon.sh repeats it every minute because a
# suspend or a driver reload can put the interrupts back on CPU 0. Nothing
# here survives a reboot, so removing this file undoes it.
BM=/mnt/UDISK/brick-muse

if [ "$1" = boot ] && ls /sys/fs/pstore/dmesg-* >/dev/null 2>&1; then
    # One file per crash, named by when the kernel saved it; kept for the owner
    # (and for the upstream issue). The newest twenty are kept.
    mkdir -p "$BM/log/crashes"
    for part in /sys/fs/pstore/dmesg-*; do
        stamp=$(date -r "$part" +%Y%m%d-%H%M%S 2>/dev/null) || continue
        [ -f "$BM/log/crashes/$stamp.txt" ] && continue
        cat /sys/fs/pstore/dmesg-* >"$BM/log/crashes/$stamp.txt" 2>/dev/null
        echo "$(date '+%F %T') tune: kept the kernel's crash record from $stamp" >>"$BM/log/musegadget.log"
    done
    ls "$BM"/log/crashes/*.txt 2>/dev/null | sort | head -n -20 | while read -r old; do rm -f "$old"; done
fi

# irq NAME MASK: serve the interrupt called NAME on the CPUs in MASK (hex bits).
irq() {
    number=$(grep -E "[[:space:]]$1\$" /proc/interrupts | head -n 1 | cut -d: -f1 | tr -d ' ')
    [ -n "$number" ] || return 0
    [ "$(cat "/proc/irq/$number/smp_affinity" 2>/dev/null)" = "$2" ] && return 0
    echo "$2" >"/proc/irq/$number/smp_affinity" 2>/dev/null
}
irq twi3 8          # the sticks' I2C bus  -> CPU 3
irq sunxi-mmc1 2    # the Wi-Fi card (SDIO) -> CPU 1
irq ledcirq 4       # the LED controller   -> CPU 2
# (xradio_irq, the Wi-Fi card's GPIO interrupt, can't be moved off CPU 0.)

# The kernel boots with loglevel 8, writing every message to the 115200-baud
# serial console with interrupts held off. Console level 3 keeps errors only;
# dmesg still records everything.
[ "$(cut -f1 /proc/sys/kernel/printk)" = 3 ] || echo "3 4 1 7" >/proc/sys/kernel/printk
exit 0
