"""Play one video on the Brick's screen with mpv, for the office's TV.

The Brick's own MPlayer cannot decode H.264, and its ffmpeg has no https. The
WiliWili app on the SD card ships libmpv (mpv 0.29 with ffmpeg 4.2 and TLS), so
this drives that library through ctypes: mpv draws with SDL (as WiliWili does)
and plays the sound with SDL too.

brickd starts this as its own process, so that a crash in the player cannot
take the Muse screen down, with the library path set to WiliWili's lib folder.

stdin, first line: {"video": url, "audio": url or "", "headers": {...},
                    "start": seconds, "volume": 0-100, "vo": "sdl", "ao": "sdl"}
stdin, later lines: pause | seek <seconds, relative> | hold <1 or -1> | release |
                    volume <change> | listen on|off | video on|off | text <words> | menu <words> |
                    load <a job like the first line> | quit
stdout, one JSON object per line: {"pos", "duration", "paused"} about once a
second, {"error": "..."} when something fails, and {"ended": reason, "pos": ...}
at the end.
"""
import ctypes
import json
import os
import select
import sys
import time


class Event(ctypes.Structure):
    _fields_ = [("event_id", ctypes.c_int), ("error", ctypes.c_int),
                ("reply_userdata", ctypes.c_uint64), ("data", ctypes.c_void_p)]


class EndFile(ctypes.Structure):
    _fields_ = [("reason", ctypes.c_int), ("error", ctypes.c_int)]


class LogMessage(ctypes.Structure):
    _fields_ = [("prefix", ctypes.c_char_p), ("level", ctypes.c_char_p), ("text", ctypes.c_char_p)]


EVENT_SHUTDOWN, EVENT_LOG, EVENT_END_FILE, EVENT_FILE_LOADED = 1, 2, 7, 8


def say(**what) -> None:
    sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    # Lines from brickd are read straight from the descriptor. Through Python's
    # buffered stdin, two orders sent together arrive in one read, select() then
    # sees nothing left, and the second waits for the next button: "listening"
    # only appeared once Y was let go.
    inbox = bytearray()

    def lines(wait: float) -> list:
        """The complete lines that have arrived; None in the list when brickd is gone."""
        got = []
        while select.select([0], [], [], wait)[0]:
            wait = 0
            data = os.read(0, 65536)
            if not data:
                got.append(None)
                break
            inbox.extend(data)
        while b"\n" in inbox:
            line, _, rest = bytes(inbox).partition(b"\n")
            inbox[:] = rest
            got.append(line.decode("utf-8", "replace"))
        return got

    first = []
    while not first:
        first = lines(5)
    if first[0] is None:
        return 2
    job = json.loads(first[0])
    waiting = first[1:]
    # The words mpv draws on the picture need a font: point fontconfig at the Brick's own.
    try:
        os.makedirs("/tmp/musegadget/fc-cache", exist_ok=True)
        with open("/tmp/musegadget/tv-fonts.conf", "w") as f:
            # Only the Brick's full font, so nothing picks its smaller "regular" one and
            # loses characters; WiliWili's font stands in for what the full one lacks.
            f.write('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
                    "<dir>/usr/trimui/res</dir><dir>/mnt/SDCARD/Apps/WiliWili/resources/font</dir>"
                    "<selectfont><rejectfont>"
                    "<glob>/usr/trimui/res/regular.ttf</glob>"
                    "<glob>/mnt/SDCARD/Apps/WiliWili/resources/font/emoji.ttf</glob>"
                    "<glob>/mnt/SDCARD/Apps/WiliWili/resources/font/keymap_*.ttf</glob>"
                    "</rejectfont></selectfont>"
                    "<cachedir>/tmp/musegadget/fc-cache</cachedir></fontconfig>")
        os.environ["FONTCONFIG_FILE"] = "/tmp/musegadget/tv-fonts.conf"
    except OSError:
        pass
    try:
        mpv = ctypes.CDLL("libmpv.so.1")
    except OSError as err:
        say(error=f"libmpv did not load: {err}")
        return 2
    mpv.mpv_create.restype = ctypes.c_void_p
    mpv.mpv_set_option_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    mpv.mpv_initialize.argtypes = [ctypes.c_void_p]
    mpv.mpv_command.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)]
    mpv.mpv_command_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    mpv.mpv_get_property_string.restype = ctypes.c_void_p
    mpv.mpv_get_property_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    mpv.mpv_free.argtypes = [ctypes.c_void_p]
    mpv.mpv_wait_event.restype = ctypes.POINTER(Event)
    mpv.mpv_wait_event.argtypes = [ctypes.c_void_p, ctypes.c_double]
    mpv.mpv_set_property_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    mpv.mpv_request_log_messages.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    mpv.mpv_terminate_destroy.argtypes = [ctypes.c_void_p]

    handle = mpv.mpv_create()
    headers = job.get("headers") or {}
    options = {
        # vo "null": sound only, and nothing is ever drawn -- for when something else has
        # the screen (the browser). The video track is dropped once the file is loaded.
        "vo": job.get("vo") or "sdl", "ao": job.get("ao") or "sdl", "force-window": "no",
        "ytdl": "no", "hwdec": "no", "fullscreen": "yes", "keepaspect": "yes",
        "input-default-bindings": "no", "input-vo-keyboard": "no", "osc": "no",
        # Keep what was fetched, so a short jump either way needs no new connection.
        "cache": "yes", "demuxer-max-bytes": "48MiB", "demuxer-max-back-bytes": "24MiB",
        "demuxer-readahead-secs": "60", "hr-seek": "no",
        "framedrop": "vo", "video-sync": "audio", "audio-buffer": "0.3",
        "osd-level": "1", "osd-bar": "yes", "osd-font-size": "34", "osd-duration": "2500",
        "osd-back-color": "#B0000000", "osd-border-size": "1", "osd-shadow-offset": "8",
        "osd-bar-align-y": "0.9", "osd-bar-h": "2.2", "osd-bar-w": "88", "osd-margin-y": "30",
        "volume": str(int(job.get("volume", 100))),
        "start": str(max(0.0, float(job.get("start") or 0))),
        "user-agent": headers.get("User-Agent", ""),
        "http-header-fields": ",".join(f"{k}: {v}" for k, v in headers.items()
                                       if k != "User-Agent" and "," not in v),
    }
    for name, value in options.items():
        if value != "":
            code = mpv.mpv_set_option_string(handle, name.encode(), value.encode())
            if code < 0:
                say(note=f"option {name}={value[:40]} refused ({code})")
    if mpv.mpv_initialize(handle) < 0:
        say(error="mpv did not start")
        return 2
    mpv.mpv_request_log_messages(handle, b"warn")

    def command(*words) -> int:
        array = (ctypes.c_char_p * (len(words) + 1))(*[w.encode() for w in words], None)
        return mpv.mpv_command(handle, array)

    def prop(name: str):
        pointer = mpv.mpv_get_property_string(handle, name.encode())
        if not pointer:
            return None
        try:
            return ctypes.string_at(pointer).decode("utf-8", "replace")
        finally:
            mpv.mpv_free(pointer)

    def number(name: str) -> float:
        try:
            return float(prop(name) or 0)
        except ValueError:
            return 0.0

    if command("loadfile", job["video"]) < 0:
        say(error="mpv refused the video")
        return 2
    audio_added = not job.get("audio")
    ended, position, last_report, started = "", float(job.get("start") or 0), 0.0, time.monotonic()
    loaded = sound_noted = switching = False
    # Scrubbing: a tap jumps 10 s; held, the position keeps moving, faster the longer
    # it is held, and the picture follows whenever a frame arrives. Each move is one
    # keyframe seek to an absolute time (mpv drops the one before if it is not done).
    hold, hold_since, next_move, target, target_at = 0, 0.0, 0.0, 0.0, 0.0

    def clock(seconds: float) -> str:
        seconds = int(max(0, seconds))
        hours, minutes = divmod(seconds // 60, 60)
        return f"{hours}:{minutes:02d}:{seconds % 60:02d}" if hours else f"{minutes}:{seconds % 60:02d}"

    def move(by: float) -> None:
        nonlocal target, target_at
        now = time.monotonic()
        base = target if now - target_at < 2.0 else number("time-pos")
        length = number("duration")
        target = max(0.0, min(base + by, length - 5 if length > 10 else base + by))
        target_at = now
        mpv.mpv_command_string(handle, f"osd-bar seek {target:.1f} absolute+keyframes".encode())
        command("show-text", f"{clock(target)} / {clock(length)}", "2500")

    while not ended:
        event = mpv.mpv_wait_event(handle, 0.2).contents
        if event.event_id == EVENT_SHUTDOWN:
            ended = "shutdown"
        elif event.event_id == EVENT_END_FILE:
            reason = ctypes.cast(event.data, ctypes.POINTER(EndFile)).contents.reason if event.data else 0
            if switching and reason == 2:   # the video before, stopped to make way for the next
                pass
            else:
                ended = "end" if loaded else "failed"
        elif event.event_id == EVENT_FILE_LOADED:
            loaded, switching = True, False
            if not audio_added:             # the sound is a stream of its own
                audio_added = True
                if command("audio-add", job["audio"], "select") < 0:
                    say(note="the sound track was refused")
            if (job.get("vo") or "sdl") == "null":   # sound only: stop decoding the picture
                mpv.mpv_set_property_string(handle, b"vid", b"no")
            say(loaded=True, vo=prop("current-vo"), ao=prop("current-ao"),
                size=f"{prop('width')}x{prop('height')}", fps=prop("container-fps"))
        elif event.event_id == EVENT_LOG and event.data:
            message = ctypes.cast(event.data, ctypes.POINTER(LogMessage)).contents
            say(log=f"[{(message.prefix or b'').decode()}] {(message.text or b'').decode('utf-8', 'replace').strip()}"[:300])
        if not loaded and time.monotonic() - started > 45:
            say(error="the video did not start within 45 seconds")
            ended = "timeout"
        arrived, waiting = waiting + lines(0), []
        for line in arrived:
            if line is None:                # brickd is gone
                ended = ended or "closed"
                break
            words = line.split()
            if not words:
                continue
            if words[0] == "quit":
                ended = "quit"
            elif words[0] == "pause":
                command("cycle", "pause")
                mpv.mpv_command_string(handle, b"show-progress")
            elif words[0] == "seek" and len(words) > 1:
                move(float(words[1]))
            elif words[0] == "hold" and len(words) > 1:
                hold = 1 if float(words[1]) > 0 else -1
                hold_since = time.monotonic()
                next_move = hold_since + 0.5
                move(10 * hold)
            elif words[0] == "release":
                hold = 0
            elif words[0] == "load":                            # another video, on the same screen
                try:
                    job = json.loads(line.split(None, 1)[1])
                except (ValueError, IndexError):
                    continue
                headers = job.get("headers") or {}
                mpv.mpv_set_property_string(handle, b"user-agent", headers.get("User-Agent", "").encode())
                switching, loaded, started = True, False, time.monotonic()
                audio_added, hold = not job.get("audio"), 0
                command("loadfile", job["video"], "replace", f"start={max(0.0, float(job.get('start') or 0)):.1f}")
            elif words[0] == "video" and len(words) > 1:
                # Off: only the sound goes on, and mpv lets go of the screen so the
                # office can be drawn; on: the picture comes back where the sound is.
                mpv.mpv_set_property_string(handle, b"vid", b"no" if words[1] == "off" else b"1")
            elif words[0] == "listen" and len(words) > 1:       # the owner is talking to Niki
                # Silent, not paused: its sound must stay out of the recording, and
                # words put over a paused picture are only drawn once it moves again.
                command("set", "mute", "yes" if words[1] == "on" else "no")
            elif words[0] in ("text", "menu"):                  # words over the picture; a menu stays
                words_shown = line.split(None, 1)[1].strip() if len(words) > 1 else ""
                command("show-text", words_shown.replace("\\n", "\n")[:900],
                        "120000" if words[0] == "menu" else "6000")
            elif words[0] == "loudness" and len(words) > 1:     # set, not changed by; nothing shown
                command("set", "volume", words[1])
            elif words[0] == "volume" and len(words) > 1:
                command("add", "volume", words[1])
                command("show-text", "Vol ${volume}", "1500")
        if hold and time.monotonic() >= next_move:
            held = time.monotonic() - hold_since
            move(hold * (10 if held < 1.5 else 30 if held < 4 else 60 if held < 8 else 300))
            next_move = time.monotonic() + 0.35
        now = time.monotonic()
        if loaded and not ended and now - last_report >= 1.0:
            last_report = now
            position = number("time-pos") or position
            if not sound_noted and now - started > 6:
                sound_noted = True              # by now the sound track has been opened, or has not
                say(note=f"sound output: {prop('current-ao')}, picture output: {prop('current-vo')}, "
                         f"dropped frames: {prop('frame-drop-count')}")
            say(pos=round(position, 1), duration=round(number("duration"), 1), paused=prop("pause") == "yes",
                drops=prop("frame-drop-count"), volume=round(number("volume")), ao=prop("current-ao"))
    position = number("time-pos") or position
    say(ended=ended, pos=round(position, 1), duration=round(number("duration"), 1))
    mpv.mpv_terminate_destroy(handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
