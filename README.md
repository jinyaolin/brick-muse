# brick-muse

Turns a **TrimUI Brick Pro** handheld into a gadget for Muse, Meta's AI agent:
your Muse gets a small pixel-art office on the Brick's screen, and you walk it
around with the d-pad to get things done — mail, tasks, files, calendar, video,
music — by voice.

![The office: your Muse, and two clones of it working on tasks at their desks](docs/screenshots/office.png)

It uses the Linux SDK from the upstream
[`facebookincubator/muse-gadget-sdk`](https://github.com/facebookincubator/muse-gadget-sdk)
(`musegadget`) and adds a layer of its own: a local API, the Muse screen drawn
straight to the framebuffer, voice calls, and a way for Muse to update this
software safely.

> This is a personal project, not an official Meta or TrimUI product. It was
> built and tested on one device (Brick Pro TG4040, stock firmware
> v1.1.1-20260717). Expect to adapt it to yours.
>
> The screenshots here are drawn by the program's own drawing code from sample
> data on a computer, in the Brick's font; they are not photos of the device.

## Contents

- [What you need](#what-you-need)
- [Install](#install)
- [Pair with your Muse](#pair-with-your-muse)
- [Using it](#using-it)
  - [Controls](#controls)
  - [The office, piece by piece](#the-office-piece-by-piece)
  - [Settings and the Muse link](#settings-and-the-muse-link)
- [Updating, and letting Muse update it](#updating-and-letting-muse-update-it)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [How it is put together](#how-it-is-put-together)
- [Known limits](#known-limits)
- [License](#license)

## What you need

**On the Brick**

- A TrimUI Brick Pro on stock firmware, connected to Wi-Fi.
- SSH access as `root` **with a key** (the scripts run ssh non-interactively,
  so a password prompt will not work). How you enable SSH depends on your
  firmware; this project does not do it for you.
- About 200 MB free on the internal storage (`/mnt/UDISK`).

**On your computer** (macOS or Linux)

- `bash`, `ssh`, `git`, `curl`, `shasum`, `tar`
- `pip3` (to download the aarch64 wheels) and [`uv`](https://docs.astral.sh/uv/)
  (to build the SDK's wheel)

**From Muse**

- A Muse account with the Muse app on your phone.
- An SDK token for this device (it starts with `mgst_`), from
  gadgets.muse.ai → Account → SDK tokens.

## Install

1. **Get the code and tell it where the Brick is.**

   ```sh
   git clone https://github.com/jinyaolin/brick-muse.git
   cd brick-muse
   export BRICK_HOST=root@<the Brick's IP address>
   ```

2. **Put Python and the Muse SDK on the Brick** (once; takes a few minutes).
   This downloads a standalone Python 3.12 and the upstream SDK, and installs
   them under `/mnt/UDISK/brick-muse`. Nothing in the stock system is replaced.

   ```sh
   ./bootstrap.sh
   ```

3. **Install this project's layer.** Run it again after any change to `brick/`.

   ```sh
   ./deploy.sh
   ```

   This also adds a **Muse** app to the Brick's main menu and a boot script
   (`/mnt/SDCARD/System/starts/brick-muse.sh`) so the services start with the
   Brick and the Muse app opens by itself (you can turn that off in the
   settings).

4. **Enter the SDK token**, on the Brick, in your own terminal. It is asked for
   without being shown and is stored only on the Brick
   (`/mnt/UDISK/brick-muse/state/sdk_token`).

   ```sh
   ssh $BRICK_HOST
   /mnt/UDISK/brick-muse/bin/set_token.sh
   ```

## Pair with your Muse

**On the Brick's screen** — open **Muse** from the main menu. A Brick that is
not paired yet shows the pairing screen; press A, then in the Muse app on your
phone add a device and choose the name shown.

![The pairing screen: steps, the Brick's Bluetooth name and a countdown](docs/screenshots/pairing.png)

When pairing succeeds the services restart and the screen returns to the main
menu; open Muse again.

**Or from a terminal** (the way this was first paired and tested):

```sh
B=/mnt/UDISK/brick-muse/bin
$B/pair.sh               # opens a 10-minute setup window; add the device in the Muse app
$B/service.sh restart    # connect to Muse
$B/musegadget info       # identity and pairing state
```

Each Muse the Brick has been paired with gets its own data (messages, tasks,
projects, calendar, settings…) under `state/profiles/<key>/`. Pair with another
Muse and it sees none of the first one's data; pair with the first again and
everything is back.

## Using it

### Controls

| Button | In the office | While reading / in a menu |
|---|---|---|
| D-pad / left stick | Walk | Move the selection, turn pages |
| **A** | Interact with the furniture in front of you | Choose, next page |
| **B** | Hold for a second to leave to the main menu | Cancel, close |
| **Y** (hold) | Talk: leaves a voice message for your Muse | |
| **Y** (double-press) | Start or end a voice call | |
| **X** | | Full-screen reading; in the calendar: month → week → day |
| **SELECT** | Switch between the office and the conversation log | |

Whenever your Muse is waiting for you to speak, it comes to the front of the
screen and looks at you. Press A to send what you said, B to cancel.

![Listening: the big portrait means "say it now"](docs/screenshots/listening.png)

What your Muse says appears in the box at the bottom. Short lines go away by
themselves; longer ones are paged with A, and X opens them over the whole
screen.

![A message from your Muse](docs/screenshots/message.png)

### The office, piece by piece

Stand in front of a piece of furniture and press A. Menu entries that start
with **Ask NIKI…** (it shows your own Muse's name) are the ones where you then
say what you want. The clock on the wall shows the time; the battery in the
bottom left corner of the room is the Brick's own (a bolt means it is plugged
in).

**Desks — hand out work.** *Ask … to do a new task*, then describe it out loud.
A clone of your Muse sits down at a free desk and works on it in the
background, with a bubble showing what it is doing; you keep the main
conversation free. Walk up to a working clone to give it more instructions at
any time. When it is done, open the result right at the desk; if it is not what
you wanted, ask for a redo and say what to change. A clone that needs your
approval raises its hand (approvals themselves are given in the Muse app).

![The desk menu](docs/screenshots/desk-menu.png)

**Filing cabinet — your projects.** Every task is a project folder, the same
one you see in the Muse app: `quest.md` (the task), `research.md`, `log.md`,
`summary.md`, and finished files in `Result/`. A note is typeset and read full
screen on the Brick the moment you pick it; a document, sheet or slide opens in
the browser with *Open in the browser*, or on your phone with a QR code.
A project can be sent back to a desk for more work (*Ask … to revise again*);
while it is out on a desk it is marked as being worked on and cannot go to a
second desk.

| The cabinet | A project |
|---|---|
| ![The cabinet's drawers](docs/screenshots/cabinet.png) | ![A project's files](docs/screenshots/cabinet-project.png) |

**Wall calendar.** *View calendar* draws your calendar as a month, a week or a
day: X switches the view, ←→ changes the day, ↑↓ the week (or scrolls a day).
*Ask … to add an event* books one by voice; you confirm before it is created.

| Month | Week | Day |
|---|---|---|
| ![Month view](docs/screenshots/calendar-month.png) | ![Week view](docs/screenshots/calendar-week.png) | ![Day view](docs/screenshots/calendar-day.png) |

**Blackboard — your goals in Muse.** Read them here; add, change or tick one
off by telling your Muse.

![The blackboard](docs/screenshots/blackboard.png)

**Mailbox.** Summaries of unread mail, a check for anything important, writing
a letter by voice (it stays a draft until you say so), and sorting the mail
(labels only, and only after you approve the plan).

![The mailbox menu](docs/screenshots/mailbox-menu.png)

**TV and jukebox.** At the TV, ask for a video by voice and pick from the
results; hold Y during playback to change what is on. The jukebox plays
internet radio channels and songs from YouTube (audio only), with its own
volume.

![The jukebox menu](docs/screenshots/jukebox-menu.png)

**Arcade cabinet and sofa.** The arcade has **2048**, a screen of its own in
the page: the rules and the drawing are the browser's, so nothing of it goes to
your Muse and it answers at once. D-pad or stick to slide — the tiles glide and
merge — X to start over, B to put it down; the board and your best score are
kept for next time, by the Brick and not by the browser. The other entries are
quiz games your Muse runs on the Brick's screen. The sofa is for small talk.

![2048: the board, with the score beside it](docs/screenshots/2048.png)

**Documents.** The Brick typesets documents itself. Your Muse sends the words
with `brick.page` — Markdown, so headings, lists, quotes, tables and code all
survive — and the Brick lays them out with the screen's own font and opens them
full screen. On the device that is about 400 ms for a 60,000-character report,
against the tens of seconds it takes an agent to write code, draw a PNG and
send it back. Long documents become a run of sheets, and only the sheet you are
on is drawn, so a forty-page report costs what one page costs (the whole daemon
peaks around 90 MB).

![A document page filling the screen](docs/screenshots/viewer.png)

The d-pad or stick scrolls and speeds up as you hold it, **A** jumps a screenful
on and turns the sheet at the foot of one, **↑** off the top goes back, **X**
cycles whole page / full width / closer, **B** closes.

A `.md` note in the cabinet is already stored on the Brick, so it opens the
moment you press the button, with nothing asked of your Muse at all. Anything
else — a document, sheet or slide — is not on the Brick, so **Open in the
browser** opens the real file in [WPE Browser](https://github.com/matweew/wpe-tsp)
if you have installed it under `Apps/`. Only one thing owns this display at a
time, so the Muse screen hands it over the way the launcher itself does and
comes back when you quit the browser. **Open on phone (QR code)** is still
there, and is the simpler route for anything behind a sign-in.

**Pictures.** When your Muse sends a picture (`brick.image`) a small preview
sits over the room; press **A** and it fills the screen, with the same keys. Ask
it to render around 1200-2000 pixels wide. The picture is bounded on the way in
(at most 8 megapixels; over 30 is refused) so that reading one never crowds out
the Muse connection. A task result that is already a picture on the Brick opens
straight away, without asking.

### Settings and the Muse link

The old computer in the top-right corner holds the settings: the language
(English, 繁體中文, 日本語, 한국어 — your Muse answers in it too), whether Muse
opens at startup, and the **Muse link**.

| Settings | Muse link |
|---|---|
| ![Settings](docs/screenshots/settings.png) | ![The Muse link menu](docs/screenshots/muse-link.png) |

*Check the connection* tries each step between the Brick and your Muse in turn
and tells you what to do about the first one that fails. *Pair again* and
*Unpair* are here as well.

![The connection check](docs/screenshots/connection-check.png)

## Updating, and letting Muse update it

- **You:** change files under `brick/` and run `./deploy.sh`. The services are
  not restarted while the Muse screen is open, a call is running or a task is
  being worked on; they pick the new version up at the next restart
  (`RESTART=1 ./deploy.sh` restarts regardless).
- **Muse:** it may change this software itself, on the Brick, by the rules in
  [`brick/SELF_UPDATE.md`](brick/SELF_UPDATE.md): check → install → self-test,
  undone automatically when something fails; changes to protected files only
  become proposals for you. `./deploy.sh` stops when Muse has changed something
  you have not seen; `./pull.sh` brings its version into `brick/` so you can
  read it with `git diff` (`FORCE=1 ./deploy.sh` deploys over it).

## Troubleshooting

Start with **old computer → Muse link → Check the connection** on the Brick.
From a terminal on the Brick:

```sh
B=/mnt/UDISK/brick-muse/bin
$B/service.sh log        # the log of all the services
$B/service.sh restart
$B/musegadget info       # identity, token and pairing state
```

- **"Niki's machine is asleep"** — the machine your Muse runs on was suspended,
  and a gadget cannot wake it. Open the Muse app on your phone and say
  something; the Brick reconnects by itself within a minute.
- **The Brick reboots when Wi-Fi comes up** — a known problem of the Brick
  Pro's stock kernel; `tune.sh` (run at every start) works around it. Do not
  undo its settings.
- **Nothing happens when a clone raises its hand** — approvals are given in the
  Muse app, not on the Brick.
- **The software itself is broken** — `guard.sh` restarts the services when the
  Muse connection has been down for 5 minutes with the network up, and puts
  back the version you last deployed after 12.

## Uninstall

On the Brick:

```sh
/mnt/UDISK/brick-muse/bin/service.sh stop
rm -rf /mnt/UDISK/brick-muse /mnt/SDCARD/Apps/Muse
rm -f /mnt/SDCARD/System/starts/brick-muse.sh
```

Then remove the device in the Muse app.

## How it is put together

- `bootstrap.sh` — once: a standalone Python 3.12, the upstream SDK and its
  dependencies, on the Brick's internal storage (`/mnt/UDISK/brick-muse`).
- `deploy.sh` — installs `brick/` on the Brick. That version also becomes the
  Brick's "original version", the one it falls back to.
- `pull.sh` — brings Muse's version of the software back into `brick/`; the
  record goes to `muse-changes/`.
- `brick/` — what is installed on the Brick:
  - `brickd.py` — the local API (127.0.0.1:8377), the back end of the page the
    Muse screen is (`/app/`), and what is left of the Brick's own screen
    (messages and `brick.ask`, drawn straight to the framebuffer: what there is
    with no browser, and what a video is watched over).
  - `web/` — **the Muse screen itself**: a page, opened by the Muse app in the
    Brick's menu with the WPE browser, which draws through DRM/KMS on the GPU
    and so cannot share /dev/fb0. The office is here: walk Niki up to a piece of
    furniture for its menu, hold X or Y to speak, tap Y twice for a call. 2048
    is here too (`game2048.js`), played in the page; brickd keeps its board in
    `state/game_2048.json`, the same file it has always been kept in. No
    build step; edit and deploy.
  - `office.py` — the room's pixel art and layout: the furniture, Niki, her
    helpers, the face that comes forward during a call, and the room and menus
    as data (`DEFAULT_OFFICE`, can be overridden with `office.json`; Muse adds
    its own menu entries with `brick.office_menu`). brickd hands the page each
    piece as a PNG (`/app/sprite/...`), so there is one drawing of the room.
  - `i18n.py`, `lang/` — the screen's texts in other languages.
  - `brick_cmd.py`, `commands.d/brick.*.json` — the commands Muse can call; all
    of them go to the local API.
  - `muse_call.py` — voice calls (`musegadget voice-call --live` with the audio
    layer replaced by arecord/aplay). One of these waits, imported and with the
    VM list in hand, so pressing Y starts the call and not three seconds of
    Python (`CALL_PREWARM=0` gives its 40 MB back).
  - `tv_resolver.py`, `tv_player.py` — finding and playing video and audio.
  - `guide.md`, `muse_service.py` — the device guide Muse reads.
  - `ble_server.py` — a Bluetooth pairing server that replaces the upstream
    file of the same name (see below).
  - `env.sh`, `musegadget` — environment, and the SDK's command with it.
  - `pair.sh`, `set_token.sh`, `service.sh`, `boot.sh`, `stayon.sh`, `tune.sh`,
    `guard.sh` — pairing, the SDK token, the services, start at boot, staying
    online with the screen off, the Wi-Fi kernel crash workaround, and the
    safety net.
  - `self_update.sh`, `selftest.py`, `selftests/`, `protected_paths.txt`,
    `SELF_UPDATE.md` — Muse updating this software itself.
  - `app/` — the Muse app for the main menu (installed to
    `/mnt/SDCARD/Apps/Muse`).
- `scratch/ble_probe.py` — connects to the Brick's pairing service over
  Bluetooth from a computer, to test it without a phone.

**Why not the upstream `install.sh`?** The Brick runs Tina Linux (OpenWrt
family): no apt, no systemd, no Python, no CA certificates, `/var` is a tmpfs,
and root is the only account. Its kernel is also built without
`CONFIG_CRYPTO_USER_API_*`, so the built-in bluetoothd offers no GATT server
(`org.bluez.GattManager1`) and upstream's Bluetooth pairing cannot work.
`brick/ble_server.py` advertises with HCI commands and implements a minimal
GATT server directly on the kernel's L2CAP attribute channel; bluetoothd must
be stopped while pairing (`pair.sh` sees to it).

## Known limits

- A Brick cannot wake a suspended Muse machine: the SDK has no call for it
  (see muse-gadget-sdk issue 529).
- Approvals that Muse asks for cannot be answered from the Brick.
- Pairing and unpairing from the Brick's own screen have been tested in
  simulation only, not yet with a phone; pairing from a terminal has.
- Voice calls are half duplex: the speaker sits right next to the microphone.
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
