#!/bin/sh
# Keep the Brick reachable while its screen is off.
#
# When the Brick has been idle for the "screen off time" in its settings, the
# stock UI (keymon) turns the screen off, a minute later takes Wi-Fi down, and
# then suspends: Muse can't reach it until someone wakes it. This keeps it
# awake and online with the screen still off:
#   - /tmp/stay_alive is the stock UI's own "don't suspend" flag (its music
#     player uses it to keep playing with the screen off). The stock menu
#     deletes it now and then, so it is put back every few seconds.
#   - keymon still takes Wi-Fi down once after the screen goes off; this brings
#     it back the way the stock UI does. Only while the screen is off: with the
#     screen on, Wi-Fi being off is the owner's own doing.
#
#   - While Niki is doing a task in the background (brickd keeps the flag
#     /tmp/musegadget/working fresh), /tmp/stay_awake is set as well: keymon's
#     flag for models that cannot suspend, which stops it turning the screen
#     off at all, and so stops it taking Wi-Fi down in the middle of the task.
#     It is taken away when the task ends, and the screen goes off as usual.
#
# The mode is in state/stay_connected (set with the brick.stay_connected command):
#   always     stay awake and online (the default)
#   charging   only while USB power is connected
#   off        let the Brick sleep as stock
# Staying awake costs battery, so below 15 % on battery it lets the Brick sleep.
BM=/mnt/UDISK/brick-muse
MODE_FILE="$BM/state/stay_connected"
OURS=/tmp/musegadget/stay_alive.ours
WORKING=/tmp/musegadget/working
AWAKE_OURS=/tmp/musegadget/stay_awake.ours
LOG="$BM/log/musegadget.log"
note() { echo "$(date '+%F %T') stayon: $*" >>"$LOG"; }
last=""
down=0
ticks=0
sick=0          # checks in a row that found Wi-Fi up but not working
mends=0
sick_since=0
kicked=0

# Starting Wi-Fi is when the Brick Pro's kernel is most likely to panic (see
# tune.sh), so the stick polling is paused for those few seconds: trimui_inputd
# is stopped, never killed, and always continued, after 10 s at the latest.
start_wifi() {
    "$BM/bin/tune.sh"
    killall -STOP trimui_inputd 2>/dev/null
    ifconfig wlan0 up
    pgrep wpa_supplicant >/dev/null || wpa_supplicant -B -D nl80211 -iwlan0 \
        -c /etc/wifi/wpa_supplicant.conf -O /etc/wifi/sockets >/dev/null 2>&1
    pgrep udhcpc >/dev/null || udhcpc -i wlan0 >/dev/null 2>&1 &
    n=0
    while [ "$n" -lt 10 ] && ! iw dev wlan0 link 2>/dev/null | grep -q "Connected to"; do
        n=$((n + 1)); sleep 1
    done
    killall -CONT trimui_inputd 2>/dev/null
}
# Wi-Fi can be "up" and still useless: not joined to the access point, no address,
# no route, no name server, or a gateway that no longer answers. One word for it.
net_state() {
    iw dev wlan0 link 2>/dev/null | grep -q "Connected to" || { echo unassociated; return; }
    ifconfig wlan0 2>/dev/null | grep -q "inet addr" || { echo no-address; return; }
    gateway=$(ip route 2>/dev/null | sed -n 's/^default via \([0-9.]*\).*/\1/p' | head -n 1)
    [ -n "$gateway" ] || { echo no-route; return; }
    grep -q "^nameserver" /etc/resolv.conf 2>/dev/null || { echo no-dns; return; }
    ping -c 1 -W 2 "$gateway" >/dev/null 2>&1 || ping -c 1 -W 3 "$gateway" >/dev/null 2>&1 || { echo gateway-silent; return; }
    echo ok
}
# Mend it, gently first: ask wpa_supplicant to join again, ask for an address
# again. Only when that has not helped three times is Wi-Fi started afresh.
mend_wifi() {
    state=$1 attempt=$2
    # (afresh at the fourth try, then every tenth: starting Wi-Fi is the risky moment, see tune.sh)
    if [ "$attempt" -ge 4 ] && [ $(((attempt - 4) % 10)) = 0 ]; then
        note "Wi-Fi still not working ($state): starting it afresh"
        killall udhcpc wpa_supplicant 2>/dev/null
        ifconfig wlan0 down; sleep 1
        start_wifi
        return
    fi
    case "$state" in
        unassociated|gateway-silent)
            rfkill unblock wifi 2>/dev/null
            wpa_cli -i wlan0 -p /etc/wifi/sockets reassociate >/dev/null 2>&1 ;;
    esac
    killall udhcpc 2>/dev/null
    udhcpc -i wlan0 >/dev/null 2>&1 &
}
# The network is back: connect to Muse now, not when the SDK's wait (up to a
# minute) runs out. Only when it is not connected, and not twice in two minutes.
kick_link() {
    now=$(date +%s)
    [ $((now - kicked)) -lt 120 ] && return
    tail -n 400 "$LOG" 2>/dev/null | grep -E "registered with the Muse|session ended|session failed|VM fetch failed" \
        | tail -n 1 | grep -q "registered with the Muse" && return
    kicked=$now
    note "the network is back: connecting to Muse again at once"
    "$BM/bin/service.sh" restart-link >/dev/null 2>&1
}
# Whatever ends this script, the sticks and buttons must not stay frozen.
trap 'killall -CONT trimui_inputd 2>/dev/null; exit 0' TERM INT

while :; do
    mode=$(cat "$MODE_FILE" 2>/dev/null); [ -n "$mode" ] || mode=always
    usb=$(cat /sys/class/power_supply/axp2202-usb/online 2>/dev/null)
    battery=$(cat /sys/class/power_supply/axp2202-battery/capacity 2>/dev/null); [ -n "$battery" ] || battery=100
    want=no
    case "$mode" in
        always) want=yes; [ "$usb" != 1 ] && [ "$battery" -lt 15 ] && want=low ;;
        charging) [ "$usb" = 1 ] && want=yes ;;
    esac
    if [ "$want" != "$last" ]; then
        case "$want" in
            yes) note "keeping the Brick awake and online (mode $mode)" ;;
            low) note "battery at $battery %: letting the Brick sleep" ;;
            no) note "letting the Brick sleep as stock (mode $mode)" ;;
        esac
        last=$want
    fi
    if [ "$want" = yes ]; then
        if [ ! -f /tmp/stay_alive ]; then
            echo 1 >/tmp/stay_alive
            mkdir -p /tmp/musegadget && touch "$OURS"
        fi
        # A task in the background: the screen (and so Wi-Fi) stays on until it ends.
        # brickd touches the flag every few seconds; one left behind by a crash goes stale.
        busy=no
        if [ -f "$WORKING" ]; then
            touched=$(date -r "$WORKING" +%s 2>/dev/null); [ -n "$touched" ] || touched=0
            [ $(($(date +%s) - touched)) -lt 120 ] && busy=yes
        fi
        if [ "$busy" = yes ]; then
            if [ ! -f "$AWAKE_OURS" ]; then
                note "a task is running: keeping the screen and Wi-Fi on until it ends"
                [ -f /tmp/stay_awake ] && touch "$AWAKE_OURS.theirs"    # not ours to take away
                touch "$AWAKE_OURS"
            fi
            [ -f /tmp/stay_awake ] || echo 1 >/tmp/stay_awake
        elif [ -f "$AWAKE_OURS" ]; then
            [ -f "$AWAKE_OURS.theirs" ] || rm -f /tmp/stay_awake
            rm -f "$AWAKE_OURS" "$AWAKE_OURS.theirs"
            note "no task running: the screen may go off again"
        fi
        # The display driver's status line reads "backlight(107)" with the screen on.
        # Off, it shows no number or 0 (the exact form has varied), so read the number.
        light=$(sed -n 's/.*backlight( *\([0-9]*\) *).*/\1/p' /sys/class/disp/disp/attr/sys 2>/dev/null | head -n 1)
        screen_off=no
        [ -z "$light" ] || [ "$light" = 0 ] && screen_off=yes
        if grep -q '"wifi":[[:space:]]*1' /mnt/UDISK/system.json 2>/dev/null \
                && { ! ifconfig wlan0 2>/dev/null | grep -q UP || ! pgrep wpa_supplicant >/dev/null; }; then
            down=$((down + 1))
            # At once with the screen off. With it on, only if Wi-Fi stays down for
            # 20 s although the settings say on (so a toggle in the menu is not fought).
            if [ "$screen_off" = yes ] || [ "$down" -ge 4 ]; then
                note "Wi-Fi was taken down (screen off: $screen_off, backlight '$light'); bringing it back"
                start_wifi
                down=0
            fi
        elif grep -q '"wifi":[[:space:]]*1' /mnt/UDISK/system.json 2>/dev/null; then
            down=0
            # Up, but does it work? Looked at every 15 s; mended after 30 s of not
            # working, then once a minute, and every step is written to the log.
            if [ $((ticks % 3)) = 0 ]; then
                state=$(net_state)
                if [ "$state" = ok ]; then
                    if [ "$mends" -gt 0 ]; then
                        note "Wi-Fi works again after $(($(date +%s) - sick_since)) s ($mends tries)"
                        kick_link
                    fi
                    sick=0; mends=0
                else
                    [ "$sick" = 0 ] && sick_since=$(date +%s)
                    sick=$((sick + 1))
                    if [ "$sick" = 2 ] || { [ "$sick" -gt 2 ] && [ $(((sick - 2) % 4)) = 0 ]; }; then
                        mends=$((mends + 1))
                        note "Wi-Fi is up but not working: $state (screen off: $screen_off, usb: $usb, battery: $battery %, $(wpa_cli -i wlan0 -p /etc/wifi/sockets status 2>/dev/null | grep wpa_state)); mending, try $mends"
                        mend_wifi "$state" "$mends"
                    fi
                fi
            fi
        else
            down=0
        fi
    elif [ -f "$OURS" ]; then
        # Only take away a flag we put there; the music player sets its own.
        rm -f /tmp/stay_alive "$OURS"
        if [ -f "$AWAKE_OURS" ]; then
            [ -f "$AWAKE_OURS.theirs" ] || rm -f /tmp/stay_awake
            rm -f "$AWAKE_OURS" "$AWAKE_OURS.theirs"
        fi
    fi
    # Keep the interrupts on their own CPUs (a suspend can move them back).
    ticks=$((ticks + 1))
    [ $((ticks % 12)) = 0 ] && "$BM/bin/tune.sh"
    sleep 5
done
