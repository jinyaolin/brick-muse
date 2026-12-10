#!/bin/sh
# Installed as /mnt/SDCARD/System/starts/brick-muse.sh: the stock boot script
# runs everything there and waits for it, so this must return at once.
# Everything happens in the background, and what happened is written to
# /mnt/SDCARD/System/brick-muse-boot.log (this boot only).
BM=/mnt/UDISK/brick-muse
(
    LOGF=/mnt/SDCARD/System/brick-muse-boot.log
    : >$LOGF
    note() { echo "$(date '+%F %T') $*" >>$LOGF; }
    note "boot script started; internal storage mounted: $(grep -c ' /mnt/UDISK ' /proc/mounts)"

    # The services. The internal storage they live on may not be there yet when
    # the boot scripts run, so wait for it rather than give up silently.
    n=0
    while [ ! -x $BM/bin/service.sh ] && [ "$n" -lt 60 ]; do n=$((n + 1)); sleep 1; done
    if [ ! -x $BM/bin/service.sh ]; then
        note "gave up: $BM/bin/service.sh did not appear in 60 s"
        exit 0
    fi
    note "service.sh found after ${n}s"
    note "service start: $($BM/bin/service.sh start 2>&1 | tr '\n' ' ')"

    # Open the Muse app by itself (state/autostart holding "off" turns this off).
    # The stock menu (MainUI) starts an app by writing /tmp/cmd_to_run.sh and
    # exiting; runtrimui.sh then runs that file and brings the menu back when the
    # app ends. So the app is started the same way: the file is written and the
    # menu is asked to end (runtrimui.sh counts that as a normal exit). Calling
    # the app while the menu is still running would leave both drawing on the
    # screen and both acting on the buttons.
    [ "$(cat $BM/state/autostart 2>/dev/null)" = off ] && { note "autostart is off"; exit 0; }
    [ -x /mnt/SDCARD/Apps/Muse/launch.sh ] || { note "the Muse app is not on the SD card"; exit 0; }
    n=0                                 # the menu up, and brickd answering
    while [ "$n" -lt 60 ]; do
        pgrep MainUI >/dev/null \
            && LD_LIBRARY_PATH=/usr/trimui/lib curl -s -m 3 http://127.0.0.1:8377/status >/dev/null 2>&1 && break
        if [ -f /tmp/cmd_to_run.sh ]; then
            note "the owner already started something; leaving it alone"
            exit 0
        fi
        n=$((n + 1)); sleep 2
    done
    if [ "$n" -ge 60 ]; then
        note "gave up: menu running: $(pgrep MainUI >/dev/null && echo yes || echo no);" \
             "brickd answering: $(LD_LIBRARY_PATH=/usr/trimui/lib curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8377/status)"
        exit 0
    fi
    sleep 4                             # let the menu finish drawing itself
    if [ -f /tmp/cmd_to_run.sh ] || ! pgrep MainUI >/dev/null; then
        note "the owner already started something; leaving it alone"
        exit 0
    fi
    echo 'cd /mnt/SDCARD/Apps/Muse; chmod a+x ./launch.sh; ./launch.sh ' >/tmp/cmd_to_run.sh
    echo './launch.sh' >/tmp/program_to_run
    killall -15 MainUI
    note "opened the Muse app (menu and brickd were ready after $((n * 2))s)"
) >/dev/null 2>&1 &
exit 0
