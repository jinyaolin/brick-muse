# brick-muse

Turns a **TrimUI Brick Pro** handheld into a gadget for Muse, Meta's AI agent.
It uses the Linux SDK from the upstream
[`facebookincubator/muse-gadget-sdk`](https://github.com/facebookincubator/muse-gadget-sdk)
(`musegadget`) and adds a thin layer of its own: a local API, a Muse screen
drawn straight to the framebuffer, voice calls, and a way for Muse to update
this software safely.

This is a personal project, not an official Meta or TrimUI product. It was
built and tested on one device (Brick Pro TG4040, stock firmware). Expect to
adapt it.

## What you get

The Muse app in the Brick's main menu opens a small pixel-art office. You walk
your Muse around it with the d-pad; each piece of furniture opens a menu:

| In the office | What it does |
|---|---|
| Mailbox | Summaries of unread mail, drafts, sorting (labels only, after you approve) |
| Desks | Hand out a task by voice; a clone of your Muse works at the desk and shows its progress. Check the result on the spot, add instructions, or ask for a redo |
| Filing cabinet | The same project folders as in the Muse app (`quest.md`, `research.md`, `log.md`, `summary.md`, `Result/`); send a project back to a desk for more work |
| Blackboard | Your goals in Muse |
| Wall calendar | Month, week and day views of your calendar; add an entry by voice |
| TV | Find a video by voice and play it |
| Jukebox | Internet radio and songs from YouTube (audio only) |
| Old computer | Settings: language (English, 繁體中文, 日本語, 한국어), opening Muse at startup, and the **Muse link**: connection check, pairing, unpairing |

Hold Y to leave a voice message, press Y twice for a voice call (half duplex:
the speaker sits next to the microphone).

Data is kept apart for each Muse the Brick has been paired with
(`state/profiles/<key>/`): pair it with another Muse and that one sees none of
it; pair it with the first again and everything is back.

## Layout

- `bootstrap.sh` — once: puts a standalone Python 3.12, the upstream SDK and
  its dependencies on the Brick's internal storage (`/mnt/UDISK/brick-muse`).
- `deploy.sh` — installs `brick/` on the Brick (run it after changing
  `brick/`). That version also becomes the Brick's "original version". It stops
  if Muse has changed the software and you have not pulled it yet (`FORCE=1`
  deploys over it). Services are not restarted while the Muse screen is open, a
  call is running or a task is being worked on (`RESTART=1` restarts anyway).
- `pull.sh` — brings Muse's version of the software back into `brick/` (read
  it with `git diff`); the record goes to `muse-changes/`.
- `brick/` — what is installed on the Brick:
  - `brickd.py` — the local API (127.0.0.1:8377) and the Muse screen (Pillow,
    straight to the framebuffer).
  - `office.py` — the office: rooms and menus are data (`DEFAULT_OFFICE`, can
    be overridden with `office.json`); Muse adds its own menu entries with
    `brick.office_menu`.
  - `i18n.py`, `lang/` — the screen's texts in other languages.
  - `brick_cmd.py`, `commands.d/brick.*.json` — the commands Muse can call; all
    of them go to the local API.
  - `muse_call.py` — voice calls (`musegadget voice-call --live` with the audio
    layer replaced by arecord/aplay).
  - `tv_resolver.py`, `tv_player.py` — finding and playing video and audio.
  - `guide.md`, `muse_service.py` — the device guide Muse reads.
  - `ble_server.py` — a Bluetooth pairing server that replaces the upstream
    file of the same name (see below).
  - `env.sh`, `musegadget` — environment, and the SDK's command with it.
  - `pair.sh`, `set_token.sh`, `service.sh`, `boot.sh`, `stayon.sh`, `tune.sh`,
    `guard.sh` — pairing, the SDK token, the services, start at boot, staying
    online with the screen off, a workaround for the Wi-Fi kernel crash, and
    the safety net.
  - `self_update.sh`, `selftest.py`, `selftests/`, `protected_paths.txt`,
    `SELF_UPDATE.md` — Muse updating this software itself: check → install →
    self-test, undone automatically on failure; protected files only become
    proposals.
  - `app/` — the Muse app for the main menu (installed to
    `/mnt/SDCARD/Apps/Muse`).
- `scratch/ble_probe.py` — connects to the Brick's pairing service over
  Bluetooth from a computer, to test it without a phone.

## Why not the upstream install.sh

The Brick runs Tina Linux (OpenWrt family): no apt, no systemd, no Python, no
CA certificates, `/var` is a tmpfs, and root is the only account. Its kernel is
also built without `CONFIG_CRYPTO_USER_API_*`, so the built-in bluetoothd offers
no GATT server (`org.bluez.GattManager1`) and upstream's Bluetooth pairing
cannot work. `brick/ble_server.py` advertises with HCI commands and implements
a minimal GATT server directly on the kernel's L2CAP attribute channel;
bluetoothd must be stopped while pairing (`pair.sh` sees to it).

## Setting up

You need SSH access to the Brick as root, and an SDK token for the device from
Muse.

```sh
export BRICK_HOST=root@<the Brick's address>
./bootstrap.sh      # once
./deploy.sh         # after every change to brick/
```

Then, on the Brick:

```sh
B=/mnt/UDISK/brick-muse/bin
$B/set_token.sh          # enter this device's SDK token
$B/service.sh start      # connect to Muse (started automatically at boot from then on)
$B/service.sh log        # read the log
$B/musegadget info       # identity and pairing state
```

Pair from the Brick itself: open the Muse app from the main menu and follow the
pairing screen (or use the old computer in the office → Muse link). From a
terminal, `$B/pair.sh` opens the same 10-minute setup window.

## Known limits

- A Brick cannot wake a suspended Muse machine: the SDK has no call for it
  (see muse-gadget-sdk issue 529). Open the Muse app on your phone and say
  something; the Brick reconnects by itself. The connection check at the old
  computer tells you when this is the reason.
- Approvals that Muse asks for cannot be answered from the Brick; the clone at
  the desk raises its hand, and you approve in the Muse app.
- Pairing and unpairing from the Brick's own screen have been tested in
  simulation only, not yet with a phone.
- The texts in the code are written in Traditional Chinese and translated for
  the screen through `brick/lang/*.json`; the requests sent to Muse are in
  Chinese with a note asking for answers in the language you chose. They call
  the Muse "Niki": a stand-in, replaced on the screen and in the requests by
  the name you gave your own Muse.

## License

Copyright 2026 Jinyao Lin. Licensed under the [Apache License, Version 2.0](LICENSE).

The Muse SDK it builds on (`facebookincubator/muse-gadget-sdk`) is a separate
project under its own Apache 2.0 license and is not included here;
`bootstrap.sh` downloads it.
