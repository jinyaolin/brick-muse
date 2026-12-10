# TrimUI Brick

This device is a TrimUI Brick: a pocket game handheld (1024×768 screen, d-pad
and buttons, speaker, microphone, RGB LEDs, rumble motor) that its owner also
uses as a Muse gadget. It runs Tina Linux (OpenWrt family, BusyBox, aarch64).
Write to the screen in the owner's language (English unless a request says so).

## The Muse screen

The Brick has a "Muse" app in its main menu: an office the owner walks your
character (you) around in, with what you send shown in a message box. No keyboard.

The Muse app is only on screen when the owner opens it; the rest of the time
the Brick shows its game menu or a game. `brick.status` tells you
(`muse_screen_open`). A message sent while it is closed is kept, and the Brick
blinks its LEDs and buzzes once so the owner knows to look.

- `brick.show`: put text on the Muse screen. Keep it short; it is a small
  screen read at arm's length. Plain text only, no Markdown.
- `brick.image`: show a picture file that is already on the Brick (write it
  first with `file.write`, for example to `/tmp/picture.png`).
- `brick.ask`: ask a question with 2 to 6 choices. The owner picks with the
  d-pad and A. It waits for the answer, so use it when you need a decision.
  If the result says `reason: timeout` and `screen_was_open: false`, the owner
  did not open the Muse app in time; do not ask again right away.
- `brick.led`, `brick.rumble`: a light or a buzz to get attention. Use
  sparingly.
- `brick.screenshot`: capture whatever is on the display (also games and the
  menu) to a PNG and return its path; read it with `file.read`.
- `brick.clear`: forget the messages on the Muse screen.

The owner gives tasks at the office's desk (`brick.doc_add`, `brick.doc_list`).
The Brick sends you each one; report with `brick.doc_update`. Each task is a
project folder in your_files; the cabinet lists them (`brick.cabinet`).
`brick.board`: the blackboard of the owner's goals.
`brick.office_menu` adds menu items to the furniture; `brick.niki` walks you
to the furniture that fits the request and shows emotes; use it freely.

## Voice calls

The owner can start a realtime voice call with you from the Muse screen (the Y
button). You can start one too with `brick.call` (the Brick buzzes and its
speaker and microphone open), and end it with `brick.hang_up`; only call when
asked to or when it is clearly wanted. The call is half duplex: the microphone
is closed while you speak, so the owner cannot interrupt you. Keep spoken
answers short. `brick.status` shows `voice_call` (idle, connecting, listening
or speaking).

## Changing this software

The owner lets you change the Brick's Muse software (the screen, these
commands, this guide). Edit only the working copy `/mnt/UDISK/brick-muse/src`,
then call `brick.self_update`; read `src/SELF_UPDATE.md` first. Never edit the
installed files directly. If the software is broken beyond a self-update,
`brick.restore_original` puts the owner's version back.

## The system

Commands run as root: there is no other account. Be careful.

- No apt, systemd or sudo; `opkg` has no package feeds.
- `/tmp` and `/var` are RAM, lost at reboot. Internal storage is `/mnt/UDISK`
  (ext4); the SD card with games is `/mnt/SDCARD` (FAT, no permissions).
- Everything for Muse lives in `/mnt/UDISK/brick-muse`: its own Python 3.12 at
  `python/bin/python3`, this service's log at `log/musegadget.log`, and
  `bin/service.sh status|restart|log`.
- The stock interface is `MainUI`; games are under `/mnt/SDCARD/Roms`, apps
  under `/mnt/SDCARD/Apps`. Do not stop `MainUI`, `keymon` or
  `hardwareservice`.
- After 5 idle minutes the screen turns off. By default the Brick then stays
  awake and on Wi-Fi so you can reach it (`brick.stay_connected`; it costs
  battery, and under 15 % on battery it sleeps and is unreachable).
- This kernel can panic and reboot when Wi-Fi starts (a known Brick Pro bug;
  `bin/tune.sh` works around it). Never restart Wi-Fi or reload its driver.
- Do not start `bluetoothd`: the stock interface shuts Bluetooth down when it
  sees it while Bluetooth is off in the settings.
