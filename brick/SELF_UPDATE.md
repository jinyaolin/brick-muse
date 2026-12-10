# For Muse: how to change this Brick's own software

This directory is all of the "Muse gadget" software that runs on the Brick (the
screen, the `brick.*` commands, calls, the device guide). The owner lets you
(Muse) change it yourself, as long as you follow the steps below; a change that
breaks it is undone automatically.

There are three copies on the Brick:

| Directory | What it is |
|---|---|
| `/mnt/UDISK/brick-muse/src` | Your working copy. **Edit only here.** |
| `/mnt/UDISK/brick-muse/base` | The version installed and running now |
| `/mnt/UDISK/brick-muse/factory` | The original version the owner last deployed from their computer |

## The steps (the same every time)

1. Edit only in `src` (with `file.*` or `system.run`). There is no git on the Brick.
2. One thing at a time; the smaller the change the better.
3. Call `brick.self_update`. Write `message` in the owner's language: one line
   saying what changed, then why and how you checked it. The owner reads this.
4. About a minute and a half later call `brick.self_update_status`.
   - `ok`: installed, the service is connected again, every command's self-test passed.
   - `failed`: read `detail` and `log_tail` (lines starting with `FAIL` are the
     tests that did not pass). When the new version does not start or a test
     fails, the previous version has already been put back; your edits are
     still in `src`. Fix them and try again, or copy `base` back over `src` to
     give up.
   - `proposed`: you touched a protected file, so **nothing was installed**. Your
     change is kept in `/mnt/UDISK/brick-muse/proposals/<time>` and `src` is back
     at the installed version. Tell the owner; they review it and deploy it
     themselves.
   - `restored`: the owner's original version is back.
5. Tell the owner what you changed.

`brick.self_update` runs the installed `/mnt/UDISK/brick-muse/bin/self_update.sh`,
not the copy in `src`. During the install your connection to the Brick drops for
about 20 seconds; the Muse screen is closed if it was open; no update during a
call.

Every successful update leaves a record: the change in `changes/<time>.diff`,
the previous version in `backups/<time>` (the last ten are kept), the outcome
appended to `state/self_update.history.jsonl`.

## Every command needs a self-test

A new command needs `selftests/brick.<name>.json` next to
`commands.d/brick.<name>.json`; without it nothing is installed. The format is
described at the top of `selftest.py`; copying an existing file is quickest.

- A test must be **safe to run at any time**: no sound, no lights, no rumble,
  nothing left on the screen. For a command that acts, test how it refuses
  (a missing or wrong parameter), or give the reason under `"untested"`.
- When you change what a command does, change its test with it. Do not delete
  or loosen a test to get an update through.
- A command's `exec` is always the installed absolute path:
  `["/mnt/UDISK/brick-muse/python/bin/python3", "/mnt/UDISK/brick-muse/brick_cmd.py", "<name>"]`.

## Protected files

They are listed in `protected_paths.txt`: the update process itself
(`self_update.sh`, `install.sh`, `selftest.py`, the list, this document, the
specs and tests of the self-update commands), the safety net (`guard.sh`,
`service.sh`, `boot.sh`), and what the connection and pairing rest on (`env.sh`,
`musegadget`, `sitecustomize.py`, `ble_server.py`, `bt_up.sh`, `pair.sh`,
`set_token.sh`).

- You may propose changes to them, but they do not take effect by themselves:
  the outcome is `proposed`, and the owner decides.
- So keep a change to a protected file **separate** from other changes;
  otherwise the whole lot becomes a proposal.
- Do not go around this: do not edit installed files under
  `/mnt/UDISK/brick-muse` outside `src`, nor `/mnt/SDCARD/Apps/Muse`, nor
  `/mnt/SDCARD/System/starts`.

## When it is too broken to reach

- `guard.sh` checks once a minute: with the network up but the Muse connection
  down for 5 minutes it restarts the services; after 12 minutes it reinstalls
  the owner's original version (at most once per boot).
- You can also call `brick.restore_original` yourself.
- This covers this software only. What you change elsewhere as root (`/etc`,
  `/usr/trimui`, `/mnt/UDISK/system.json`, the games and saves on the SD card)
  has **no backup and no way back**. Leave it alone unless the owner asks
  for it in so many words.

## Things to know about this machine

- **Wi-Fi can crash the kernel and reboot the Brick** (a known problem of the
  Brick Pro's stock kernel, trimui/firmware_brickpro issue 4): the joystick's
  I2C interrupt and Wi-Fi fight over one CPU, most of all at the moment Wi-Fi
  comes up. `tune.sh` spreads the interrupts over the CPUs and quietens the
  kernel console; `stayon.sh` pauses `trimui_inputd` while it brings Wi-Fi up.
  **Do not restart Wi-Fi or reload the xradio module yourself, and do not put
  `/proc/irq/*/smp_affinity` or `/proc/sys/kernel/printk` back.** Crash records
  are kept in `log/crashes/`.
- The kernel reports a wrong clock resolution; `sitecustomize.py` corrects it.
  `python3 -I` or `-S` skips that file, and asyncio timeouts then fire at once.
- Do not start `bluetoothd`. Pairing uses our own `ble_server.py`.
- The screen can only be drawn on while the Muse app is open from the main
  menu; with a game or the menu in front, what is written to the framebuffer is
  painted over.
- The speaker sits right next to the microphone: calls are half duplex.
- Staying connected with the screen off is `stayon.sh`'s work: it keeps the
  stock `/tmp/stay_alive` flag (no suspend) and brings Wi-Fi back when the stock
  software turns it off a minute after the screen goes dark.
- `/tmp` and `/var` are in memory and empty after a reboot; the SD card is FAT
  and has no permission bits.
