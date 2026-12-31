"""brickd: the Brick's own local API, and the Muse screen.

One small daemon that owns the Brick's hardware on Muse's behalf, the way the
Reachy daemon does for the robot. It listens on 127.0.0.1 only; the `brick.*`
Muse commands (brick_cmd.py) and the Muse app's launcher are its clients.

    GET  /status                 battery, temperature, unread count, whether the Muse screen is open
    POST /show    {text, title?, notify?}        add a message to the Muse screen
    POST /image   {path, caption?, notify?}      add a picture
    POST /ask     {question, options, timeout_s?} ask the person to pick; waits for the answer
    POST /led     {color?, effect?, cycles?, duration_ms?, zone?}
    POST /rumble  {ms?}
    POST /screenshot                              capture the display to a PNG
    POST /clear                                   forget the messages
    POST /call/start, /call/stop                  a realtime voice call with Muse (muse_call.py)
    POST /doc/add {title, body}, GET /doc/list, POST /doc/update {id, status?, result?}
                                                  the filing cabinet's documents (tasks for Muse)
    POST /office/menu {station, label, prompt?, remove?}  add or remove one of Muse's own menu items
    POST /ui/run                                  open the Brick's own screen; returns when it is closed
    POST /ui/close                                close it, as the B button does

The Muse screen is a page in a browser. `web/` is served under /app/ and the
data it needs under /app/api/; the Muse app in the Brick's menu runs the WPE
browser on it, which draws through DRM/KMS on the GPU. The room the owner
walks Niki around is drawn there, from this daemon's own pixel art (office.py,
handed over a piece at a time as PNGs) so that there is one drawing of it.

What is left of the Brick's own screen -- Pillow straight to /dev/fb0 -- is the
messages as they arrive and a question from Muse to answer. It is what there is
with no browser installed, and what a video is watched over. Both of us are
handed every button by evdev, so this daemon keeps its hands off them while the
browser has the display (`browser_has_screen`).

While nobody is looking at either, a new message blinks the LEDs and buzzes.
"""

from __future__ import annotations

import base64
import fcntl
import io
import json
import os
import re
import shlex
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

import office as office_view
import i18n
from i18n import T

BM = Path("/mnt/UDISK/brick-muse")
STATE = Path(os.environ.get("MUSEGADGET_STATE_DIR") or BM / "state")
ACCOUNT_FILE = STATE / "account.json"    # which Muse this Brick is paired with: {"key", "paired_at"}
PAIRING_FILE = STATE / "pairing.json"
# What belongs to the owner (messages, tasks, the cabinet, the calendar, settings)
# is kept apart for each Muse the Brick has been paired with, under
# state/profiles/<key>/: pair it with another Muse and that one sees none of it;
# pair it with the first again and everything is back. What belongs to the
# Brick itself (its identity, the pairing, the SDK token) stays in state/.
PERSONAL = ("inbox.json", "quick_replies.json", "documents.json", "projects", "folders", "jukebox.json", "tv.json",
            "settings.json", "cabinet.json", "board.json", "calendar.json", "mail_report.json", "quick_chat",
            "office_menus.json", "game_2048.json", "pages")


def account_key(machine_id: str) -> str:
    import hashlib
    return hashlib.sha256(machine_id.encode()).hexdigest()[:16] if machine_id else ""


def muse_machine() -> dict:
    """The machine Niki runs on, as Muse's API gives it for this pairing:
    {"id", "state"} ("RUNNING", "SUSPENDED"...); {} when it cannot be had. The id
    is what tells one paired Muse from another; a suspended machine is why a
    Brick that is online still cannot reach her."""
    try:
        import urllib.request
        os.environ.setdefault("MUSEGADGET_STATE_DIR", str(PAIRING_FILE.parent))
        from musegadget import config, muse_api, tls
        from musegadget.link_client import user_agent
        pairing = config.load_json(config.PAIRING_FILE)
        request = urllib.request.Request(muse_api.api_root(pairing.get("api_url_v2", "")) + muse_api.FETCH_PATH)
        request.add_header("Authorization", "Bearer " + pairing["access_token"])
        request.add_header("X-API-Version", "1.0.0")
        request.add_header("User-Agent", user_agent())
        with urllib.request.urlopen(request, timeout=10, context=tls.client_context()) as answer:
            machines = json.loads(answer.read()).get("vm_list") or []
        chosen = next((m for m in machines if m.get("default")), machines[0] if machines else {})
        return {"id": str(chosen.get("vm_id") or ""), "state": str(chosen.get("vm_state") or "")}
    except Exception:
        return {}


def remember_account() -> str:
    """Note which Muse the present pairing is with (asked of Muse); "" if it cannot be told now."""
    key = account_key(muse_machine().get("id", ""))
    if key:
        try:
            ACCOUNT_FILE.write_text(json.dumps({"key": key, "paired_at": int(time.time())}), encoding="utf-8")
        except OSError:
            return ""
    return key


def _data_dir() -> Path:
    """Where the paired Muse's own data is kept (see PERSONAL)."""
    try:
        key = str(json.loads(ACCOUNT_FILE.read_text(encoding="utf-8")).get("key") or "")
    except (OSError, ValueError, AttributeError):
        key = ""
    if PAIRING_FILE.exists() and not key:
        key = remember_account()        # paired from the command line, or before accounts were told apart
    if not PAIRING_FILE.exists():
        key = "unpaired"                # nobody's: an unpaired Brick shows nothing of anyone's
    elif not key or not key.isalnum():
        return STATE                    # paired before accounts were told apart, and not yet known whose
    data = STATE / "profiles" / key
    if key != "unpaired" and not data.exists():
        # The data from before accounts were told apart belongs to this pairing.
        legacy = [name for name in PERSONAL if (STATE / name).exists()]
        try:
            data.mkdir(parents=True, exist_ok=True)
            for name in legacy:
                os.replace(STATE / name, data / name)
            tasks = data / "documents.json"
            if tasks.exists():          # the tasks name their folders by full path
                text = tasks.read_text(encoding="utf-8")
                tasks.write_text(text.replace(str(STATE / "folders"), str(data / "folders")), encoding="utf-8")
        except OSError:
            pass
    try:
        data.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return data


DEVICE_STATE, STATE = STATE, _data_dir()     # from here on STATE is the paired Muse's own
INBOX = STATE / "inbox.json"
QUICK_REPLIES = STATE / "quick_replies.json"
DOCS = STATE / "documents.json"
PROJECT_COPIES = STATE / "projects"     # the notes of each project, copied here by Muse to be read
FOLDERS = STATE / "folders"         # one directory per task folder, for its files
PAGES = STATE / "pages"             # documents Muse sent to be read here (brick.page), the last few kept
PAGES_KEPT = 5
MAX_PAGE_CHARS = 60_000             # a document the page lays out; past this, the heart of it
MAX_DOCS = 40
TASK_WAIT_S = 600                   # how long a task's first answer is waited for
PORT = 8377
W, H = 1024, 768
FONT_PATHS = ("/usr/trimui/res/full.ttf", "/usr/trimui/res/regular.ttf",
              "/mnt/SDCARD/Themes/TRIMUI Syber/msyh.ttf")
MAX_MESSAGES = 100
REPLY_WAIT_S = 180
CALL_STATE = Path("/tmp/musegadget/call.json")
CALL_MAX_S = 600
# Hold one imported muse_call.py waiting, so a call starts in about a second
# instead of five. CALL_PREWARM=0 gives its ~35 MB back (Call.warm_up).
CALL_PREWARM = os.environ.get("CALL_PREWARM", "1") != "0"
BROWSER = Path("/mnt/SDCARD/Apps/WPE/launch.sh")    # the WPE browser, if the owner installed it
CMD_TO_RUN = Path("/tmp/cmd_to_run.sh")             # how MainUI itself hands the screen to an app
# The Muse screen as a page, read in the browser: `web/` is served under /app/ and the data it
# needs under /app/api/. Not /ui/, which already means something here (/ui/run, /ui/close are
# how the daemon is told to show or hide the screen), and a path must not mean two things.
UI_DIR = BM / "web"
UI_URL = "http://127.0.0.1:8377/app/"               # the page, for handing the screen back to it
UI_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript",
            ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
            ".jpg": "image/jpeg", ".webp": "image/webp", ".woff2": "font/woff2",
            ".ttf": "font/ttf", ".ico": "image/x-icon", ".txt": "text/plain"}
UI_EVENT_HZ = 4.0                   # how often the event stream looks for a change
# A comment line now and then, so a quiet stream is not taken for a dead one -- and, the
# other way round, so a stream whose page has gone is found out quickly. That matters now
# that the page is the interface: while it counts as being in front, a message arriving
# goes to it instead of blinking the light, and nobody is there to read it.
UI_HEARTBEAT_S = 3.0
KEYS_KEPT = 200                     # the last keys the page was handed (/app/api/keys, a bench)
_keys_seen: list[dict] = []
_keys_lock = threading.Lock()

DEFAULT_QUICK_REPLIES = [
    "嗨,Niki",
    "現在有什麼要提醒我的嗎?",
    "今天的行程是什麼?",
    "幫我看一下這台 Brick 的狀態",
    "講個笑話",
]

# Colours (R, G, B).
BG = (16, 18, 24)
PANEL = (30, 34, 44)
TEXT = (236, 238, 242)
DIM = (140, 148, 164)
ACCENT = (120, 170, 255)
ME = (52, 92, 160)
MUSE = (44, 50, 64)
WARN = (255, 196, 96)

# evdev codes of "TRIMUI Player1".
EV_KEY, EV_ABS = 1, 3
BTN_B, BTN_A, BTN_Y, BTN_X = 304, 305, 307, 308
BTN_L1, BTN_R1, BTN_SELECT, BTN_START, BTN_MENU = 310, 311, 314, 315, 316
KEY_F1, KEY_F2 = 59, 60             # the Brick's two Fn buttons
ABS_HAT0X, ABS_HAT0Y = 16, 17
INPUT_NAME = "TRIMUI Player1"

FBIOGET_VSCREENINFO = 0x4600


def log(*args) -> None:
    print(time.strftime("%F %T"), "brickd:", *args, flush=True)


# -- Hardware -----------------------------------------------------------------

def _read(path: str, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def _write(path: str, value) -> None:
    Path(path).write_text(str(value))


def battery() -> dict:
    base = "/sys/class/power_supply/axp2202-battery/"
    return {
        "percent": int(_read(base + "capacity", "-1") or -1),
        "status": _read(base + "status", "unknown"),
        "usb_power": _read("/sys/class/power_supply/axp2202-usb/online") == "1",
    }


LED_EFFECTS = {"off": 0, "linear": 1, "breath": 2, "sniff": 3, "static": 4,
               "blink": 5, "blink2": 6, "blink3": 7}
LED_ZONES = ("m", "lr", "l", "r", "f1", "f2")


def led(color: str = "78AAFF", effect: str = "blink", cycles: int = 3,
        duration_ms: int = 600, zone: str = "all") -> None:
    color = color.strip().lstrip("#").upper()
    if len(color) != 6 or any(c not in "0123456789ABCDEF" for c in color):
        raise ValueError("color must be RRGGBB hex")
    if effect not in LED_EFFECTS:
        raise ValueError(f"effect must be one of {', '.join(LED_EFFECTS)}")
    zones = ("m", "lr") if zone == "all" else (zone,)
    if any(z not in LED_ZONES for z in zones):
        raise ValueError(f"zone must be all or one of {', '.join(LED_ZONES)}")
    base = "/sys/class/led_anim/"
    _write(base + "effect_enable", 1)
    for z in zones:
        _write(base + f"effect_rgb_hex_{z}", color + " ")
        _write(base + f"effect_cycles_{z}", max(-1, min(int(cycles), 100)))
        _write(base + f"effect_duration_{z}", max(50, min(int(duration_ms), 10000)))
        _write(base + f"effect_{z}", LED_EFFECTS[effect])


_rumble_lock = threading.Lock()


def rumble(ms: int = 200) -> None:
    ms = max(20, min(int(ms), 2000))

    def run() -> None:
        with _rumble_lock:
            try:
                _write("/sys/class/gpio/gpio227/value", 1)
                time.sleep(ms / 1000)
            finally:
                _write("/sys/class/gpio/gpio227/value", 0)

    threading.Thread(target=run, daemon=True).start()


def screenshot() -> str:
    path = "/tmp/brick-screenshot.png"
    subprocess.run(["/usr/trimui/bin/fbscreencap", path], check=True, timeout=15,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


class Framebuffer:
    """Writes whole frames to /dev/fb0 (1024x768, 32 bpp, B G R A)."""

    def __init__(self) -> None:
        self._fd = os.open("/dev/fb0", os.O_RDWR)

    def show(self, image: Image.Image) -> None:
        # The stock UI page-flips within a tall virtual screen; draw on the
        # page that is being displayed.
        info = fcntl.ioctl(self._fd, FBIOGET_VSCREENINFO, bytes(160))
        xres, yres, _, _, _, yoffset = struct.unpack_from("<6I", info)
        if (xres, yres) != image.size:
            image = image.resize((xres, yres))
        data = image.convert("RGBA").tobytes("raw", "BGRA")
        os.pwrite(self._fd, data, yoffset * xres * 4)

    def show_boxes(self, image: Image.Image, boxes: list) -> None:
        """Write only the given (left, top, right, bottom) parts of a full-size frame."""
        info = fcntl.ioctl(self._fd, FBIOGET_VSCREENINFO, bytes(160))
        xres, _, _, _, _, yoffset = struct.unpack_from("<6I", info)
        for box in boxes:
            x0, y0, x1, y1 = box
            data = image.crop(box).convert("RGBA").tobytes("raw", "BGRA")
            if x0 == 0 and x1 == xres:
                os.pwrite(self._fd, data, (yoffset + y0) * xres * 4)
                continue
            width = (x1 - x0) * 4
            for row in range(y1 - y0):
                os.pwrite(self._fd, data[row * width:(row + 1) * width],
                          ((yoffset + y0 + row) * xres + x0) * 4)


# -- Messages -----------------------------------------------------------------

class Inbox:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.messages: list[dict] = []
        self.unread = 0
        try:
            saved = json.loads(INBOX.read_text(encoding="utf-8"))
            self.messages = saved.get("messages", [])[-MAX_MESSAGES:]
            self.unread = int(saved.get("unread", 0))
        except (OSError, ValueError):
            pass

    def add(self, role: str, text: str = "", **extra) -> dict:
        message = {"role": role, "text": text, "time": time.time(), **extra}
        with self.lock:
            self.messages.append(message)
            del self.messages[:-MAX_MESSAGES]
        return message

    def save(self) -> None:
        with self.lock:
            data = {"messages": self.messages, "unread": self.unread}
        tmp = INBOX.with_suffix(".tmp")
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, INBOX)
        except OSError as err:
            log("could not save the inbox:", err)


# -- Voice calls ----------------------------------------------------------------

class Call:
    """One realtime voice call at a time, run by muse_call.py in its own process."""

    LABELS = {"connecting": "接通中…", "listening": "聆聽中,請說話", "speaking": "Muse 說話中"}

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen | None = None
        self.warm: subprocess.Popen | None = None
        self.started = 0.0

    def active(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def _spawn(self, waiting: bool) -> subprocess.Popen:
        log_file = open(BM / "log/musegadget.log", "ab")
        try:
            return subprocess.Popen(
                [sys.executable, str(BM / "muse_call.py"), "--overall-timeout", str(CALL_MAX_S)]
                + (["--prewarm"] if waiting else []),
                stdin=subprocess.PIPE if waiting else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=log_file)
        finally:
            log_file.close()

    def warm_up(self) -> None:
        """Keep one muse_call.py waiting, so pressing Y starts the call itself
        rather than 3 s of Python (muse_call.py says what it has paid for). It
        costs about 35 MB and holds no microphone; a call takes the waiting
        process over, and the next one is readied when that call ends."""
        if not CALL_PREWARM:
            return
        with self.lock:
            if self.active() or (self.warm is not None and self.warm.poll() is None):
                return
            try:
                self.warm = self._spawn(True)
            except OSError:
                self.warm = None

    def watch_warm(self) -> None:
        while True:
            self.warm_up()
            time.sleep(60)

    def state(self) -> str:
        if not self.active():
            return "idle"
        try:
            data = json.loads(CALL_STATE.read_text())
            if data.get("pid") == self.process.pid and data.get("state") in self.LABELS:
                return data["state"]
        except (OSError, ValueError):
            pass
        return "connecting"

    def start(self) -> dict:
        with self.lock:
            if self.active():
                return {"started": False, "reason": "a call is already running", "state": self.state()}
            waiting = self.warm if self.warm is not None and self.warm.poll() is None else None
            self.warm = None
            if waiting is not None:
                try:
                    waiting.stdin.write(b"go\n")
                    waiting.stdin.flush()
                    waiting.stdin.close()
                except OSError:
                    waiting.kill()
                    waiting = None
            self.process = waiting if waiting is not None else self._spawn(False)
            self.started = time.time()
            threading.Thread(target=self._watch, args=(self.process, self.started), daemon=True).start()
        log("voice call started" + ("" if waiting is None else " (was waiting)"))
        screen.invalidate()
        return {"started": True}

    def stop(self) -> dict:
        with self.lock:
            process = self.process if self.active() else None
        if process is None:
            return {"stopped": False, "reason": "no call is running"}
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
        return {"stopped": True}

    def _watch(self, process: subprocess.Popen, started: float) -> None:
        output = process.stdout.read().decode("utf-8", "replace")
        process.wait()
        seconds = int(time.time() - started)
        reason = ""
        for line in output.splitlines():
            if "call ended:" in line:
                reason = line.split("call ended:", 1)[1].strip(" .")
        log(f"voice call ended after {seconds}s: {reason or process.returncode}")
        reasons = {"idle_timeout": "太久沒說話", "overall_timeout": "通話時間到", "remote_stop": "Muse 掛斷",
                   "cancelled": "已掛斷", "interrupted": "已掛斷", "no_speech": "沒有聽到聲音"}
        # 130 and -SIGINT are a hang-up (the Y button, brick.hang_up, leaving the screen).
        if process.returncode in (130, -signal.SIGINT) and not reason:
            reason = "interrupted"
        if process.returncode not in (0, None, 130, -signal.SIGINT) and not reason:
            text = "通話沒有接通,請看一下網路。"
        else:
            text = f"通話結束({seconds // 60}:{seconds % 60:02d})"
            if reasons.get(reason):
                text += f":{reasons[reason]}"
        post("system", text, notify_person=False, title="語音通話")
        self.warm_up()                  # ready the next call while nobody is waiting


call = Call()


# -- Voice notes ----------------------------------------------------------------

class VoiceNote:
    """A recording made while Y is held: 16 kHz mono WAV, at most about a minute."""

    PATH = "/tmp/musegadget/voice-note.wav"
    MAX_S = 55          # musegadget takes voice notes up to 2 MiB

    def __init__(self) -> None:
        os.makedirs(os.path.dirname(self.PATH), exist_ok=True)
        self.started = time.monotonic()
        self.process = subprocess.Popen(
            ["arecord", "-q", "-D", "hw:0,0", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "wav", self.PATH],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def seconds(self) -> float:
        return time.monotonic() - self.started

    def _end(self) -> None:
        self.process.send_signal(signal.SIGINT)     # arecord then writes the WAV header
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()

    def stop(self) -> bytes:
        seconds = self.seconds()
        self._end()
        try:
            with open(self.PATH, "rb") as f:
                data = f.read()
        except OSError:
            data = b""
        self.length = seconds
        return data

    def cancel(self) -> None:
        self._end()


def project_name(value) -> str:
    """A project's folder name on Muse's side, from a name or a path into it."""
    path = " ".join(str(value or "").replace("\\", "/").split())
    if "your_files/" in path:
        path = path.split("your_files/", 1)[1]
    return path.strip("/").split("/")[0][:40]


class Documents:
    """The filing cabinet: task folders, each with a brief, a status, a result
    and the things Muse made for it (Google Docs, Sheets and Slides as links,
    other files in the folder's own directory under state/folders/).

    The owner dictates a task (Muse turns the voice note into a folder with
    brick.doc_add) or asks Muse for one from the phone. A new folder is handed
    to Muse at once; Muse reports back with brick.doc_update.
    """

    STATUSES = ("todo", "working", "done", "failed")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        try:
            data = json.loads(DOCS.read_text(encoding="utf-8"))
            self.items = [d for d in data.get("documents", []) if isinstance(d, dict) and "id" in d]
            self.next_id = int(data.get("next_id", 1))
        except (OSError, ValueError):
            self.items, self.next_id = [], 1
        for document in self.items:         # nothing survives a restart half done
            if document.get("status") == "working":
                document["status"] = "todo"
        # Whatever is out of the cabinet lies on a desk, where the owner can get at
        # it: a task that lost its desk (an older version dropped it when filing
        # failed) is put on a free one.
        out = [d for d in self.items if not d.get("filed")]
        free = [n for n in (1, 2, 3, 0) if n not in {d.get("desk") for d in out}]
        for document in sorted(out, key=lambda d: -d.get("updated", 0)):
            if "desk" not in document and free:
                document["desk"] = free.pop(0)

    def _save(self) -> None:
        tmp = DOCS.with_suffix(".tmp")
        STATE.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"next_id": self.next_id, "documents": self.items},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, DOCS)

    def list(self) -> list:
        with self.lock:
            return [dict(d) for d in self.items]

    def get(self, doc_id):
        with self.lock:
            return next((dict(d) for d in self.items if d["id"] == doc_id), None)

    def add(self, title: str, body: str, project: str = "") -> dict:
        title, body = title.strip()[:24], body.strip()[:4000]
        project = project_name(project)
        if not title or not body:
            raise ValueError("title and body are required")
        with self.lock:
            out = next((d for d in self.items if project and d.get("project") == project and not d.get("filed")), None)
            if out is not None:             # a project is on one desk at a time, until it is filed back
                raise ValueError(f"project {project} is already on the desk as task {out['id']} ({out['title']}); "
                                 "it cannot be taken out again until that task is filed. Tell the owner to add "
                                 "instructions to that task at its desk instead.")
            if len(self.items) >= MAX_DOCS:
                raise ValueError(f"the filing cabinet is full ({MAX_DOCS} documents); delete some first")
            folder = FOLDERS / str(self.next_id)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "brief.md").write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
            document = {"id": self.next_id, "title": title, "body": body, "status": "todo",
                        "result": "", "outputs": [], "folder": str(folder), "project": project,
                        "created": time.time(), "updated": time.time()}
            self.next_id += 1
            self.items.append(document)
            self._save()
            return dict(document)

    @staticmethod
    def _outputs(value) -> list:
        """Muse's list of what it made, checked: each item a title and a link or a path."""
        if not isinstance(value, list):
            raise ValueError("outputs must be a list of {title, url or path, kind}")
        outputs = []
        for item in value[:12]:
            if not isinstance(item, dict):
                raise ValueError("each output must be an object: {title, url or path, kind}")
            url, path = str(item.get("url") or "").strip(), str(item.get("path") or "").strip()
            if url and not url.startswith(("https://", "http://")):
                raise ValueError("an output's url must start with https://")
            if not url and not path:
                raise ValueError("each output needs a url or a path")
            outputs.append({"title": str(item.get("title") or url or path)[:40], "url": url[:600],
                            "path": path[:300], "kind": str(item.get("kind") or "")[:20]})
        return outputs

    def update(self, doc_id, status=None, result=None, outputs=None, filed=None, project=None, title=None) -> dict:
        if status is not None and status not in self.STATUSES:
            raise ValueError(f"status must be one of {', '.join(self.STATUSES)}")
        if outputs is not None:
            outputs = self._outputs(outputs)
        with self.lock:
            document = next((d for d in self.items if d["id"] == doc_id), None)
            if document is None:
                raise ValueError(f"no document with id {doc_id}")
            if status is not None:
                document["status"] = status
            if result is not None:
                document["result"] = str(result).strip()[:4000]
            if outputs is not None:
                document["outputs"] = outputs
            if title is not None and " ".join(str(title).split()):
                document["title"] = " ".join(str(title).split())[:24]   # what is being done to it now
            if project is not None and project_name(project):
                document["project"] = project_name(project)
            if filed is not None:               # in the cabinet (true), or back on the desk
                document["filed"] = bool(filed)     # (it keeps its desk's number: filing may be undone)
            document["updated"] = time.time()
            self._save()
            return dict(document)

    def set_desk(self, doc_id, slot) -> None:
        """Note which desk a task is done at. A finished task stays on its desk,
        to be looked at there, until it is filed or the desk is needed again."""
        with self.lock:
            for document in self.items:
                if document["id"] == doc_id and slot is not None:
                    document["desk"] = slot
                elif document.get("desk") == slot or document["id"] == doc_id:
                    document.pop("desk", None)
            self._save()

    def set_chat(self, doc_id, chat: str) -> None:
        """Remember the chat a task was done in: a change asked for afterwards goes there."""
        with self.lock:
            for document in self.items:
                if document["id"] == doc_id:
                    document["chat"] = chat
            self._save()

    def parked(self) -> dict:
        """The tasks lying on a desk with nobody at them: finished ones, and ones
        a restart interrupted: {desk: folder}."""
        with self.lock:
            return {d["desk"]: dict(d) for d in self.items
                    if "desk" in d and not d.get("filed") and d["status"] in ("done", "failed", "todo")}

    def sort(self, groups) -> dict:
        """Muse's tidying: each folder gets the short name of the group it belongs in."""
        if not isinstance(groups, list) or not groups:
            raise ValueError("groups must be a list of {category, ids}")
        wanted = {}
        for group in groups[:12]:
            if not isinstance(group, dict) or not isinstance(group.get("ids"), list):
                raise ValueError("each group must be {category: a short name, ids: [folder numbers]}")
            name = " ".join(str(group.get("category") or "").split())[:8]
            if not name:
                raise ValueError("each group needs a category name")
            for doc_id in group["ids"]:
                wanted[doc_id] = name
        with self.lock:
            known = {d["id"] for d in self.items}
            unknown = [i for i in wanted if i not in known]
            if unknown:
                raise ValueError(f"no folder with id {unknown[0]}")
            for document in self.items:
                if document["id"] in wanted:
                    document["category"] = wanted[document["id"]]
            self._save()
            counts = {}
            for document in self.items:
                key = document.get("category") or "未分類"
                counts[key] = counts.get(key, 0) + 1
            return counts

    def delete(self, doc_id) -> None:
        import shutil
        with self.lock:
            self.items = [d for d in self.items if d["id"] != doc_id]
            self._save()
        shutil.rmtree(FOLDERS / str(doc_id), ignore_errors=True)


documents = Documents()


class Jukebox:
    """The office's jukebox: SomaFM's listener-supported radio channels, decoded
    by the stock ffmpeg and played through the shared speaker device. It goes
    quiet for a voice call and comes back after it."""

    CHANNELS_URL = "https://somafm.com/channels.json"
    CACHE = DEVICE_STATE / "somafm_channels.json"
    SETTINGS = STATE / "jukebox.json"
    DEVICE = "default"
    FALLBACK = [("groovesalad", "Groove Salad", "ambient"), ("dronezone", "Drone Zone", "ambient"),
                ("indiepop", "Indie Pop Rocks!", "alternative"), ("secretagent", "Secret Agent", "lounge"),
                ("lush", "Lush", "electronic"), ("u80s", "Underground 80s", "80s"),
                ("seventies", "Left Coast 70s", "70s"), ("defcon", "DEF CON Radio", "electronic")]

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.channel = None             # {"id", "title", "genre"} while one is chosen
        self.held_for_call = False
        self.now = ""                   # "artist - title" of the song on air
        self.started = 0.0
        self.speaker = None
        self.volume = 60                # percent, the jukebox's own (not the Brick's volume keys)
        try:
            self.volume = max(0, min(100, int(json.loads(self.SETTINGS.read_text())["volume"])))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self._channels = [{"id": i, "title": t, "genre": g, "description": ""} for i, t, g in self.FALLBACK]
        try:
            self._channels = json.loads(self.CACHE.read_text(encoding="utf-8")) or self._channels
        except (OSError, ValueError):
            pass

    def refresh_channels(self) -> None:
        try:
            if self.CACHE.exists() and time.time() - self.CACHE.stat().st_mtime < 86400:
                return
            import urllib.request
            with urllib.request.urlopen(self.CHANNELS_URL, timeout=20) as response:
                listed = json.load(response)["channels"]
            listed.sort(key=lambda c: -int(c.get("listeners") or 0))
            channels = [{"id": str(c["id"]), "title": str(c["title"]), "genre": str(c.get("genre") or ""),
                         "description": str(c.get("description") or "")[:160]} for c in listed
                        if re.fullmatch(r"[a-z0-9]{1,32}", str(c.get("id") or ""))]
            if channels:
                self._channels = channels
                tmp = self.CACHE.with_suffix(".tmp")
                tmp.write_text(json.dumps(channels, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.CACHE)
        except Exception as err:
            log("could not refresh the SomaFM channel list:", repr(err))

    def channels(self) -> list:
        return list(self._channels)

    def find(self, wanted: str):
        """A channel by id, or the first whose title, genre or description has the words."""
        wanted = wanted.strip().lower()
        if not wanted:
            return None
        for channel in self._channels:
            if channel["id"] == wanted or channel["title"].lower() == wanted:
                return channel
        for key in ("title", "genre", "description"):
            for channel in self._channels:
                if wanted in channel[key].lower():
                    return channel
        return None

    def _start(self) -> None:
        """ffmpeg decodes the stream, a thread here sets the loudness, aplay plays it."""
        url = f"http://ice1.somafm.com/{self.channel['id']}-128-mp3"
        decoder = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
             "-reconnect_delay_max", "15", "-i", url, "-f", "s16le", "-ar", "48000", "-ac", "2", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        speaker = subprocess.Popen(
            ["aplay", "-q", "-D", self.DEVICE, "-f", "S16_LE", "-r", "48000", "-c", "2", "-t", "raw",
             "--buffer-time=250000"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            fcntl.fcntl(speaker.stdin.fileno(), 1031, 16384)    # F_SETPIPE_SZ: a change is heard soon
        except OSError:
            pass
        self.process, self.speaker = decoder, speaker
        self.started = time.time()
        threading.Thread(target=self._pump, args=(decoder, speaker), daemon=True).start()

    def _pump(self, decoder, speaker) -> None:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)     # gone in Python 3.13; this is 3.12
            import audioop
        try:
            while True:
                data = decoder.stdout.read(9600)                # 50 ms
                if not data:
                    break
                gain = (self.volume / 100) ** 2                 # so the steps sound even
                speaker.stdin.write(audioop.mul(data[:len(data) & ~1], 2, gain))
                speaker.stdin.flush()
        except (OSError, ValueError):
            pass
        for process in (decoder, speaker):
            try:
                process.kill()
            except OSError:
                pass

    def _halt(self) -> None:
        processes = [p for p in (self.process, getattr(self, "speaker", None)) if p is not None]
        self.process = self.speaker = None
        for process in processes:
            try:
                process.kill()
            except OSError:
                pass
        for process in processes:
            try:
                process.wait(timeout=3)
            except Exception:
                pass

    def _save(self) -> None:
        """The loudness, and the channel on air so a restart of brickd picks it up again."""
        try:
            self.SETTINGS.write_text(json.dumps({"volume": self.volume, "channel": self.channel}),
                                     encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def clear_strays() -> None:
        """Stop players a previous brickd left behind: they would go on playing
        the old channel under the new one, with nothing here able to stop them."""
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == os.getpid():
                continue
            try:
                with open(f"/proc/{entry}/cmdline", "rb") as f:
                    words = f.read().split(b"\0")
            except OSError:
                continue
            name = os.path.basename(words[0]) if words and words[0] else b""
            ours = ((name == b"ffmpeg" and any(b"somafm.com" in w for w in words))
                    or (name == b"aplay" and b"48000" in words and b"raw" in words)
                    or (name == b"sh" and any(b"somafm.com" in w for w in words)))
            if ours:
                try:
                    os.kill(int(entry), signal.SIGKILL)
                except OSError:
                    pass

    def resume(self) -> None:
        """At start: clear leftovers, then go back to the channel that was on."""
        self.clear_strays()
        try:
            saved = json.loads(self.SETTINGS.read_text(encoding="utf-8")).get("channel")
        except (OSError, ValueError, AttributeError):
            saved = None
        if isinstance(saved, dict) and re.fullmatch(r"[a-z0-9]{1,32}", str(saved.get("id") or "")):
            self.play({"id": saved["id"], "title": str(saved.get("title") or saved["id"]),
                       "genre": str(saved.get("genre") or ""), "description": ""})

    def set_volume(self, volume) -> int:
        self.volume = max(0, min(100, int(volume)))
        self._save()
        screen.invalidate()
        return self.volume

    def play(self, channel: dict) -> None:
        with self.lock:
            self._halt()
            self.channel, self.now = channel, ""
            self.held_for_call = call.state() != "idle"
            if not self.held_for_call:
                self._start()
            self._save()
        screen.invalidate()

    def stop(self) -> None:
        with self.lock:
            self._halt()
            self.channel, self.now, self.held_for_call = None, "", False
            self._save()
        screen.invalidate()

    def state(self) -> dict:
        channel = self.channel
        if channel is None:
            return {"playing": False, "volume": self.volume}
        return {"playing": not self.held_for_call, "paused_for_call": self.held_for_call, "volume": self.volume,
                "channel": channel["id"], "title": channel["title"], "now": self.now}

    def watch(self) -> None:
        """Forever: step aside for calls, restart a stream that died, follow the song on air."""
        import urllib.request
        asked = 0.0
        while True:
            time.sleep(1)
            try:
                with self.lock:
                    if self.channel is None:
                        continue
                    in_call = call.state() != "idle" or tv.active or bool(tv.loading)     # or the TV is on
                    if in_call and not self.held_for_call:
                        self._halt()
                        self.held_for_call = True
                    elif not in_call and self.held_for_call:
                        self.held_for_call = False
                        self._start()
                    elif (not in_call and self.process is not None and self.process.poll() is not None
                          and time.time() - self.started > 5):
                        self._start()               # the stream dropped
                    channel = self.channel
                if time.time() - asked >= 20 and screen.foreground:
                    asked = time.time()
                    with urllib.request.urlopen(f"https://somafm.com/songs/{channel['id']}.json", timeout=10) as r:
                        song = json.load(r)["songs"][0]
                    now = " - ".join(x for x in (str(song.get("artist") or ""), str(song.get("title") or "")) if x)
                    if self.channel is channel and now != self.now:
                        self.now = now[:80]
                        screen.invalidate()
            except Exception as err:
                log("jukebox:", repr(err))
                time.sleep(5)


jukebox = Jukebox()


class TV:
    """The office's TV: YouTube, found with yt-dlp and played by tv_player.py
    (mpv from the WiliWili app's libraries). While a video plays it has the
    whole screen and the buttons; the office comes back when it ends.

    This goes around YouTube's own player, which YouTube's terms do not allow
    and which YouTube breaks from time to time; the owner chose to have it.
    """

    STORE = STATE / "tv.json"
    MPV_LIBS = "/mnt/SDCARD/Apps/WiliWili/lib"
    PLAYER = BM / "tv_player.py"
    PYTHON = BM / "python" / "bin" / "python3"

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.resolver, self.resolver_lock = None, threading.Lock()
        self.menu = None                # {"videos", "index"}: a choice shown over the playing video
        self.background = False         # playing with only its sound: the office has the screen
        self.preview = None             # (video id, its thumbnail) for the office's little TV
        self.process = None
        self.loading = ""               # title of the video being fetched
        self.now = None                 # {"id", "title", "pos", "duration", "paused"} while playing
        self.results: list = []         # the last search: [{"id", "title", "duration", "channel"}]
        self.query = ""
        self.found_at = 0.0             # when that search landed, for a screen to notice
        self.history: list = []         # watched, newest first, with the position reached
        self.height = 480
        self.volume = 100
        self.last_error = ""
        try:
            saved = json.loads(self.STORE.read_text(encoding="utf-8"))
            self.history = [h for h in saved.get("history", []) if isinstance(h, dict) and h.get("id")][:30]
            self.height = int(saved.get("height", 480))
            self.volume = int(saved.get("volume", 100))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self) -> None:
        try:
            tmp = self.STORE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"history": self.history[:30], "height": self.height,
                                       "volume": self.volume}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.STORE)
        except OSError:
            pass

    @property
    def active(self) -> bool:
        return self.process is not None

    @property
    def on_screen(self) -> bool:
        """A video has the screen and the buttons (it is on, and not in the background)."""
        return self.process is not None and not self.background

    def fetch_preview(self, video_id: str) -> None:
        """The video's thumbnail, for the screen of the TV in the office while it
        plays behind. Fetched once per video, off the main path."""
        if self.preview and self.preview[0] == video_id:
            return

        def fetch() -> None:
            try:
                import io
                import urllib.request
                with urllib.request.urlopen(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg", timeout=15) as r:
                    picture = Image.open(io.BytesIO(r.read(600_000))).convert("RGB")
                self.preview = (video_id, picture)
                screen.invalidate()
            except Exception as err:
                log("TV: no thumbnail:", repr(err))

        threading.Thread(target=fetch, daemon=True).start()

    def to_background(self, behind: bool) -> None:
        """Fn: leave the video playing with only its sound and show the office, or bring it back."""
        if not self.active or behind == self.background:
            return
        self.menu = None
        if behind:
            self.send("text")
            self.send("video off")
            time.sleep(0.4)                 # mpv lets go of the screen
            self.background = True
        else:
            self.background = False
            self.send("video on")
        screen.invalidate()

    def _ask(self, request: dict, timeout: float = 60.0) -> dict:
        """One question to tv_resolver.py, which stays running between questions
        (started here when needed; it leaves by itself when idle)."""
        with self.resolver_lock:
            for attempt in (1, 2):
                worker = self.resolver
                try:
                    if worker is None or worker.poll() is not None:
                        worker = self.resolver = subprocess.Popen(
                            [str(self.PYTHON), str(BM / "tv_resolver.py")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                        self._answer(worker, 40)                    # its "ready" line
                    worker.stdin.write(json.dumps(request) + "\n")
                    worker.stdin.flush()
                    reply = self._answer(worker, timeout)
                    break
                except (OSError, ValueError, TimeoutError) as err:
                    if worker is not None:
                        worker.kill()
                    self.resolver = None
                    if attempt == 2:
                        raise RuntimeError(f"could not reach YouTube ({err})") from None
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error") or "yt-dlp failed")[:200])
        return reply

    @staticmethod
    def _answer(worker, timeout: float) -> dict:
        import select
        if not select.select([worker.stdout], [], [], timeout)[0]:
            raise TimeoutError("no answer in time")
        line = worker.stdout.readline()
        if not line:
            raise OSError("the resolver stopped")
        return json.loads(line)

    def warm(self) -> None:
        """Start the resolver ahead of the first search, so that one is quick too."""
        try:
            self._ask({"op": "ping"}, 40)
        except RuntimeError:
            pass

    def search(self, query: str, count: int = 8) -> list:
        query = " ".join(query.split())[:120]
        if not query:
            raise ValueError("query is required")
        results = self._ask({"op": "search", "query": query, "count": count})["results"]
        for video in results:
            video["title"] = drawable(video["title"]) or video["id"]
        self.query, self.results, self.found_at = query, results, time.time()
        return results

    @staticmethod
    def video_id(text: str):
        """The id in a YouTube link, or the text itself when it already is one."""
        text = text.strip()
        found = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([\w-]{11})", text)
        if found:
            return found.group(1)
        return text if re.fullmatch(r"[\w-]{11}", text) else None

    def play(self, video: dict, start: float = 0.0, background: bool = False) -> None:
        """Fetch the video's streams and hand the screen to the player. Blocks until
        it has started or failed. A video already on keeps playing until the new
        one's streams are in hand, then the same player switches over: the screen
        never goes back to the office in between.

        `background` starts it with the picture already off, so mpv never takes the
        screen at all. That is what the page in the browser asks for: the browser is
        holding the display, and two things cannot have it at once."""
        if not os.path.isdir(self.MPV_LIBS):
            raise RuntimeError("the TV needs the WiliWili app on the SD card (it plays with its mpv library)")
        if self.active:
            self.send("text 即將播放:" + (video.get("title") or "…")[:24])
        self.loading, self.last_error = video.get("title") or video["id"], ""
        screen.invalidate()
        try:
            info = self._ask({"op": "resolve", "id": video["id"], "height": self.height})
            formats = [{"height": info.get("height")}]
            job = {"video": info["video"], "audio": info["audio"], "headers": info["headers"],
                   "start": start, "volume": self.volume}
            if background:
                # No video output at all, so mpv never goes near the screen. The video
                # track stays selected until the file is loaded: a stream whose sound is
                # a separate track is only added then, and with nothing selected mpv ends
                # the file before it gets that far ("No video or audio streams selected").
                job["vo"] = "null"
            title = drawable(str(info.get("title") or video.get("title") or video["id"])[:90])
            if self.active and not video.get("title"):
                self.send("text 即將播放:" + title[:24])
            log(f"TV: resolved {video['id']} in {info.get('took')}s as {info.get('kind')}, "
                f"{int(info.get('duration') or 0)}s long")
            environment = dict(os.environ, LD_LIBRARY_PATH=f"{self.MPV_LIBS}:/usr/trimui/lib:"
                               + os.environ.get("LD_LIBRARY_PATH", ""))
            self.fetch_preview(video["id"])
            fresh = {"id": video["id"], "title": title, "pos": start,
                     "duration": float(info.get("duration") or 0), "paused": False}
            with self.lock:
                process = self.process
                if process is not None and process.poll() is None:      # switch the running player over
                    try:
                        process.stdin.write("load " + json.dumps(job) + "\n")
                        process.stdin.flush()
                        # A new video is worth looking at -- unless whoever asked cannot be
                        # shown one, in which case the picture stays off.
                        if self.background != background:
                            self.background = background
                            process.stdin.write("video off\n" if background else "video on\n")
                            process.stdin.flush()
                        self._remember(self.now)
                        self.now = fresh
                        log(f"TV: switched to {video['id']} at {formats[0].get('height')}p")
                        return
                    except (OSError, ValueError):
                        pass                                            # it just ended: start a new one
                process = subprocess.Popen([str(self.PYTHON), str(self.PLAYER)], stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                           env=environment)
                process.stdin.write(json.dumps(job) + "\n")
                process.stdin.flush()
                self.now = fresh
                self.process = process
                self.background = background
            log(f"TV: playing {video['id']} at {formats[0].get('height')}p from {start:.0f}s")
            threading.Thread(target=self._follow, args=(process,), daemon=True).start()
        except Exception as err:
            self.last_error = str(err)[:200]
            log("TV: could not play:", repr(err))
            raise
        finally:
            self.loading = ""
            screen.invalidate()

    def _remember(self, watched) -> None:
        """Put a video that was on into the history, with where it was left."""
        if not watched:
            return
        finished = watched["duration"] and watched["pos"] >= watched["duration"] - 15
        entry = {"id": watched["id"], "title": watched["title"], "duration": int(watched["duration"]),
                 "pos": 0 if finished else int(watched["pos"])}
        self.history = [entry] + [h for h in self.history if h["id"] != entry["id"]]
        self._save()

    def _follow(self, process) -> None:
        """Read the player's reports until it ends, then give the screen back."""
        for line in process.stdout:
            if not line.startswith("{"):
                continue
            try:
                report = json.loads(line)
            except ValueError:
                continue
            now = self.now
            if "pos" in report and now is not None:
                now.update(pos=report["pos"], paused=bool(report.get("paused")))
                if report.get("duration"):
                    now["duration"] = report["duration"]
                if "volume" in report:
                    self.volume = int(report["volume"])
            if any(key in report for key in ("error", "note", "log", "loaded", "ended")):
                log("TV:", json.dumps(report, ensure_ascii=False)[:300])
            if report.get("error"):
                self.last_error = str(report["error"])[:200]
        process.wait()
        with self.lock:
            if self.process is process:
                self.process = None
            watched, self.now, self.menu, self.background = self.now, None, None, False
        self._remember(watched)
        log("TV: player ended")
        if self.last_error and getattr(screen, "office", None):
            notice(f"電視播不出來:{self.last_error}")
        screen.invalidate()

    # -- A choice of videos, over the one that is playing -------------------------

    def open_menu(self, videos: list) -> None:
        self.menu = {"videos": videos[:8], "index": 0}
        self._draw_menu()

    def _draw_menu(self) -> None:
        menu = self.menu
        if menu is None:
            self.send("text")
            return
        lines = ["選一部:  ↑↓ 選擇   A 播放   B 取消"]
        for number, video in enumerate(menu["videos"]):
            seconds = int(video.get("duration") or 0)
            length = f"{seconds // 60}:{seconds % 60:02d}" if seconds else "直播"
            title = video["title"] if len(video["title"]) <= 20 else video["title"][:19] + "…"
            lines.append(f"{'>> ' if number == menu['index'] else '     '}{title}  {length}")
        self.send("menu " + "\\n".join(line.replace("\\", "/") for line in lines))

    def _menu_key(self, name: str) -> None:
        menu = self.menu
        if name in ("up", "down"):
            menu["index"] = (menu["index"] + (1 if name == "down" else -1)) % len(menu["videos"])
            self._draw_menu()
        elif name == "B":
            self.menu = None
            self.send("text")
        elif name == "A":
            video, self.menu = menu["videos"][menu["index"]], None

            def switch() -> None:
                try:
                    self.play(video)
                except Exception as err:
                    self.send("text 播不出來:" + str(err)[:60])

            threading.Thread(target=switch, daemon=True).start()

    def key(self, name: str) -> None:
        """A button while a video plays."""
        if self.menu is not None:
            if name in ("up", "down", "A", "B"):
                self._menu_key(name)
            elif name == "X":
                self.menu = None
                self.send("text")
            return
        if name == "X":                     # the list last searched for, to pick another from
            if self.results:
                self.open_menu(self.results)
            else:
                self.send("text 還沒有搜尋結果,按住 Y 請NIKI找影片")
            return
        orders = {"A": "pause", "left": "hold -1", "right": "hold 1", "release": "release",
                  "L1": "seek -60", "R1": "seek 60", "up": "volume 5", "down": "volume -5", "B": "quit"}
        order = orders.get(name)
        if order is not None:
            self.send(order)

    def send(self, order: str) -> None:
        if order.startswith("text "):       # words over the picture: in the owner's language
            order = T(order)
        process = self.process
        if process is None:
            return
        try:
            process.stdin.write(" ".join(order.split()) + "\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass
        self._debug_shot(order.split()[0] if order.split() else "")

    def _debug_shot(self, what: str) -> None:
        """While /tmp/musegadget/tv_debug exists, keep a screenshot of what each
        order put over the picture, for checking the words drawn there."""
        if not os.path.exists("/tmp/musegadget/tv_debug"):
            return

        def shoot() -> None:
            time.sleep(0.9)
            try:
                folder = "/tmp/musegadget/tvshots"
                os.makedirs(folder, exist_ok=True)
                old = sorted(os.listdir(folder))
                for name in old[:-14]:
                    os.remove(os.path.join(folder, name))
                path = os.path.join(folder, f"{time.strftime('%H%M%S')}-{what}.png")
                subprocess.run(["/usr/trimui/bin/fbscreencap", path], timeout=15,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass

        threading.Thread(target=shoot, daemon=True).start()

    def stop(self) -> None:
        process = self.process
        if process is None:
            return
        self.key("B")
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()

    def state(self) -> dict:
        now = self.now
        if now is None:
            return {"playing": False, **({"loading": self.loading} if self.loading else {}),
                    **({"last_error": self.last_error} if self.last_error else {})}
        return {"playing": True, **now}


tv = TV()


class Music:
    """Songs from YouTube on the jukebox: the same search and the same player as
    the TV, with only the sound track fetched and nothing put on the screen. A
    search is a playlist: when a song ends the next one starts. The buttons act
    on the player here on the Brick, so they answer at once."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.queue: list = []           # the songs of the search being played
        self.index = 0
        self.query, self.results, self.found_at = "", [], 0.0
        self.now = None                 # {"id", "title", "pos", "duration", "paused"}
        self.loading = ""
        self.last_error = ""
        self.wanted = 0                 # counts play requests: a newer one cancels an older one's start
        self.held = False               # paused for a call or the TV

    @property
    def active(self) -> bool:
        return self.process is not None or bool(self.loading)

    def search(self, query: str, count: int = 10) -> list:
        query = " ".join(query.split())[:120]
        if not query:
            raise ValueError("query is required: what to listen to")
        results = tv._ask({"op": "search", "query": query, "count": count}).get("results") or []
        for video in results:
            video["title"] = drawable(video.get("title") or "")
        self.query, self.results, self.found_at = query, results, time.time()
        return results

    def play(self, index: int, songs=None) -> None:
        """Play one song of the list (and the rest after it). Blocks until it has started or failed."""
        if not os.path.isdir(tv.MPV_LIBS):
            raise RuntimeError("the jukebox's songs need the WiliWili app on the SD card (they play with its mpv library)")
        with self.lock:
            if songs is not None:
                self.queue = list(songs)
            if not 0 <= index < len(self.queue):
                raise ValueError("no such song in the list")
            self.index, song = index, self.queue[index]
            self.wanted += 1
            mine = self.wanted
            self.loading, self.last_error = song.get("title") or song["id"], ""
        screen.invalidate()
        try:
            jukebox.stop()                  # one thing on the speaker at a time
            tv.stop()
            info = tv._ask({"op": "resolve", "id": song["id"], "audio": True})
            if mine != self.wanted:         # another song was asked for meanwhile
                return
            job = {"video": info["video"], "audio": info.get("audio") or "", "headers": info["headers"],
                   "start": 0, "volume": jukebox.volume, "vo": "null"}
            environment = dict(os.environ, LD_LIBRARY_PATH=f"{tv.MPV_LIBS}:/usr/trimui/lib:"
                               + os.environ.get("LD_LIBRARY_PATH", ""))
            self._halt()
            process = subprocess.Popen([str(tv.PYTHON), str(tv.PLAYER)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                       env=environment)
            process.stdin.write(json.dumps(job) + "\n")
            process.stdin.flush()
            with self.lock:
                self.process, self.held = process, False
                self.now = {"id": song["id"], "title": drawable(str(info.get("title") or song.get("title") or "")[:90]),
                            "pos": 0.0, "duration": float(info.get("duration") or 0), "paused": False}
            log(f"jukebox: playing {song['id']} ({info.get('kind')}, resolved in {info.get('took')}s)")
            threading.Thread(target=self._follow, args=(process, mine), daemon=True).start()
        except Exception as err:
            self.last_error = str(err)[:200]
            log("jukebox: could not play the song:", repr(err))
            raise
        finally:
            if mine == self.wanted:
                self.loading = ""
            screen.invalidate()

    def _follow(self, process, mine: int) -> None:
        """Read the player's reports until the song ends; then the next one."""
        ended = ""
        for line in process.stdout:
            if not line.startswith("{"):
                continue
            try:
                report = json.loads(line)
            except ValueError:
                continue
            now = self.now
            if "pos" in report and now is not None and self.process is process:
                now.update(pos=report["pos"], paused=bool(report.get("paused")))
                if report.get("duration"):
                    now["duration"] = report["duration"]
            if report.get("error"):
                self.last_error = str(report["error"])[:200]
                log("jukebox:", self.last_error)
            if "ended" in report:
                ended = str(report["ended"])
        process.wait()
        with self.lock:
            if self.process is not process:
                return                      # replaced by another song
            self.process, self.now = None, None
            more = ended == "end" and mine == self.wanted and self.index + 1 < len(self.queue)
            following = self.index + 1
        screen.invalidate()
        if more:
            try:
                self.play(following)
            except Exception:
                pass

    def _halt(self) -> None:
        with self.lock:
            process, self.process, self.now = self.process, None, None
        if process is None:
            return
        try:
            process.stdin.write("quit\n")
            process.stdin.flush()
            process.wait(timeout=3)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            process.kill()

    def send(self, order: str) -> None:
        process = self.process
        if process is not None:
            try:
                process.stdin.write(order + "\n")
                process.stdin.flush()
            except (OSError, ValueError):
                pass

    def pause(self) -> None:
        self.held = False
        self.send("pause")

    def step(self, by: int) -> None:
        with self.lock:
            following = self.index + by
        if 0 <= following < len(self.queue):
            self.play(following)

    def stop(self) -> None:
        self.wanted += 1                    # nothing follows
        self.loading = ""
        self._halt()
        screen.invalidate()

    def set_volume(self, volume: int) -> None:
        self.send(f"loudness {int(volume)}")

    def watch(self) -> None:
        """Forever: step aside for a call or the TV, and come back after."""
        while True:
            time.sleep(1)
            now = self.now
            if self.process is None or now is None:
                continue
            busy = call.state() != "idle" or tv.active or bool(tv.loading)
            if busy and not self.held and not now.get("paused"):
                self.send("pause")
                self.held = True
            elif not busy and self.held:
                self.held = False
                if now.get("paused"):
                    self.send("pause")

    def state(self) -> dict:
        now = self.now
        if now is None:
            return {"playing": False, **({"loading": self.loading} if self.loading else {}),
                    **({"last_error": self.last_error} if self.last_error else {})}
        return {"playing": not now.get("paused"), "song": now["title"], "pos": now["pos"],
                "duration": now["duration"], "paused": bool(now.get("paused")),
                "number": self.index + 1, "of": len(self.queue)}


music = Music()

_drawable: dict = {}


def drawable(text: str) -> str:
    """The text without what the Brick's font cannot draw. YouTube titles are full
    of emoji, and each one would come out as an empty box."""
    try:
        font = screen.font(32)
        if "" not in _drawable:
            _drawable[""] = bytes(font.getmask("\uffff"))      # how a missing character looks
        kept = []
        for char in text:
            if char not in _drawable:
                code = ord(char)
                joiner = code in (0x200D, 0x20E3) or 0xFE00 <= code <= 0xFE0F or 0x1F3FB <= code <= 0x1F3FF
                _drawable[char] = (char.isspace() or (not joiner and code < 0x1F000
                                                      and bytes(font.getmask(char)) != _drawable[""]))
            if _drawable[char]:
                kept.append(char)
        return " ".join("".join(kept).split())
    except Exception:
        return text


def tv_command(body: dict) -> dict:
    action = str(body.get("action") or "status").strip()
    if action == "status":
        return tv.state()
    if action == "stop":
        tv.stop()
        return {"ok": True}
    if action == "search":
        results = tv.search(str(body.get("query") or ""))
        if tv.on_screen and results:
            tv.open_menu(results)               # over the video that is playing
        # Otherwise the page puts the list up: it watches `tv.found` for a search landing,
        # the way the office used to open its menu.
        return {"ok": True, "shown_on_screen": looking(), "results": results,
                "note": "the owner picks one on the Brick; do not start one yourself"}
    if action == "play":
        if not looking():
            raise ValueError("the Muse screen is closed; the TV only plays while the owner has it open")
        wanted = str(body.get("video") or "").strip()
        if not wanted:
            raise ValueError("video is required: a YouTube link or id, or words to search for")
        found = tv.video_id(wanted)
        video = {"id": found, "title": ""} if found else (tv.search(wanted, 3) or [None])[0]
        if video is None:
            raise ValueError("nothing found for that")
        tv.play(video)
        return {"ok": True, **tv.state()}
    raise ValueError("action must be search, play, stop or status")


def jukebox_command(body: dict) -> dict:
    action = str(body.get("action") or "").strip()
    if body.get("volume") is not None:
        volume = body["volume"]
        if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 100:
            raise ValueError("volume is a number from 0 to 100")
        jukebox.set_volume(volume)
        if action in ("", "status", "volume"):
            return {"ok": True, **jukebox.state()}
    if action == "list":
        return {"channels": [{k: c[k] for k in ("id", "title", "genre")} for c in jukebox.channels()]}
    if action == "stop":
        jukebox.stop()
        music.stop()
        return {"ok": True, **jukebox.state()}
    if action in ("songs", "song"):
        songs = music.search(str(body.get("query") or ""))
        if not songs:
            raise ValueError("nothing found for that on YouTube")
        if action == "song":                # asked for by name: the first one, the rest follow it
            threading.Thread(target=hooks.music_play, args=(0, songs), daemon=True).start()
            return {"ok": True, "playing": songs[0]["title"], "then": len(songs) - 1}
        return {"ok": True, "shown_on_screen": looking(), "results": songs,
                "note": "the owner picks one on the Brick; do not start one yourself"}
    if action == "play":
        channel = jukebox.find(str(body.get("channel") or ""))
        if channel is None:
            raise ValueError("no such channel: give a SomaFM channel id or a word from its title or genre "
                             "(action list shows them)")
        music.stop()
        jukebox.play(channel)
        return {"ok": True, **jukebox.state()}
    if action in ("", "status"):
        return {**jukebox.state(), "youtube": music.state()}
    raise ValueError("action must be play, stop, list, songs, song or status")

DICTATION_PROMPT = (
    "這段語音是我口述的一件任務。請用 brick.doc_add 指令替它開一件工作(會放在我 Brick 的辦公桌上):"
    "title 是 12 個字以內的標題,body 是我口述的完整內容(整理成通順的文字,不要漏掉細節)。"
    "如果指令回覆說已經有同主題的專案或工作,不要硬開第二個:是要修改那個專案就加上 project 再送一次;"
    "我明確說要另開新的才加 new true;分不出來就用 brick.ask 問我。"
    "開好之後 Brick 會自動再把這個任務交給你執行,所以現在不要開始做,只回覆一句「已開檔案夾:」加上標題。")


MAX_WORKERS_SHOWN = 4               # desks in the office; more tasks can run unseen
STAGES = {"working": "工作中", "thinking": "思考中", "researching": "研究中", "planning": "規劃中",
          "processing": "處理中", "generating": "產生中", "executing": "執行中", "responding": "回覆中",
          "listening": "聆聽中", "speaking": "說話中", "other": "工作中"}
_workers: dict = {}                 # folder id -> {"slot", "stage", "title"} while its task runs
_workers_lock = threading.Lock()


LANGUAGES = {"en": "English", "zh-TW": "繁體中文", "ja": "日本語", "ko": "한국어"}
DEFAULT_LANGUAGE = "en"           # until the owner picks another at the old computer in the office
SETTINGS_FILE = STATE / "settings.json"
AUTOSTART_FILE = DEVICE_STATE / "autostart"


class Settings:
    """What the owner sets at the old computer in the corner of the office: the
    language Niki speaks (and the clones' captions are put into), and whether
    the Muse app opens by itself after a boot."""

    def __init__(self) -> None:
        self.language = DEFAULT_LANGUAGE
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if saved.get("language") in LANGUAGES:
                self.language = saved["language"]
        except (OSError, ValueError, AttributeError):
            pass

    def set_language(self, code: str) -> None:
        if code not in LANGUAGES:
            raise ValueError(f"language must be one of {', '.join(LANGUAGES)}")
        self.language = code
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            SETTINGS_FILE.write_text(json.dumps({"language": code}), encoding="utf-8")
        except OSError as err:
            log("could not save the settings:", err)

    def language_note(self) -> str:
        """A line for every message to Muse, when the owner chose another language than the one the Brick writes in."""
        if self.language == "zh-TW":
            return ""
        name = LANGUAGES[self.language]
        return (f"\n(語言設定:{name}。請用{name}回覆我,語氣親切自然;brick.ask、brick.show 和其他會顯示在 Brick 上的文字、"
                f"以及你新建檔案和目標的內容,也都用{name}。)")

    @staticmethod
    def autostart() -> bool:
        try:
            return AUTOSTART_FILE.read_text(encoding="utf-8").strip() != "off"
        except OSError:
            return True

    @staticmethod
    def set_autostart(on: bool) -> None:
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            AUTOSTART_FILE.write_text("on\n" if on else "off\n", encoding="utf-8")
        except OSError as err:
            log("could not save the autostart setting:", err)


settings = Settings()
i18n.set_language(settings.language)


class MuseName:
    """The name the owner gave their Muse, as the musegadget service reads it from
    Muse. It is remembered with the pairing's data and shown wherever the Brick's
    texts say Niki (see i18n); until it has been heard once, she is "Muse"."""

    FILE = STATE / "muse_name.json"

    def __init__(self) -> None:
        self.name = ""
        try:
            self.name = str(json.loads(self.FILE.read_text(encoding="utf-8")).get("name") or "")
        except (OSError, ValueError, AttributeError):
            pass
        i18n.set_name(self.name or "Muse")

    def ask(self) -> str:
        """Ask the service now; "" while it does not know (not connected yet)."""
        path = os.environ.get("MUSEGADGET_SOCKET") or "/tmp/musegadget/musegadget.sock"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(8)
                sock.connect(path)
                sock.sendall(b'{"op": "muse_name"}\n')
                reply = json.loads(sock.makefile("rb").readline())
        except (OSError, ValueError):
            return ""
        name = reply.get("muse_name") if isinstance(reply, dict) else None
        name = " ".join(name.split())[:24] if isinstance(name, str) else ""
        if name and name != self.name:
            self.name = name
            i18n.set_name(name)
            try:
                self.FILE.write_text(json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            log("the owner's Muse is called", name)
            screen.invalidate()
        return name

    def run(self) -> None:
        """Soon after the service connects, and now and then in case she is renamed."""
        while True:
            time.sleep(600 if self.ask() else 15)


muse_name = MuseName()


class StageWords:
    """Muse says what it is doing in English ("Checking Google Docs"). Over a
    clone's head that is shown in the owner's language: each new phrase is put to
    Muse once, in a chat kept for it, and remembered; until the answer is in, the
    general word for the kind of work stands in."""

    FILE = DEVICE_STATE / "stage_words.json"

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.words: dict = {}           # {language: {english: translated}}
        self.pending: set = set()
        self.chat = ""
        try:
            saved = json.loads(self.FILE.read_text(encoding="utf-8"))
            self.words = {k: dict(v) for k, v in (saved.get("words") or {}).items() if isinstance(v, dict)}
            self.chat = str(saved.get("chat") or "")
        except (OSError, ValueError, AttributeError):
            pass

    def show(self, text: str, fallback: str) -> str:
        """The phrase in the owner's language, or its stand-in while it is being asked for."""
        language = settings.language
        if language == "en" or not text or not text.isascii():
            return text or fallback
        with self.lock:
            known = self.words.get(language, {}).get(text)
            if known:
                return known
            if len(text) <= 80:
                self.pending.add(text)
        return fallback if language == "zh-TW" else text

    def run(self) -> None:
        import uuid
        while True:
            time.sleep(3)
            language = settings.language
            with self.lock:
                batch = sorted(self.pending)[:12]
            if not batch or language == "en":
                continue
            try:
                self.chat = str(uuid.UUID(self.chat))
            except ValueError:
                self.chat = str(uuid.uuid4())
            name = LANGUAGES[language] + ("(台灣用語)" if language == "zh-TW" else "")
            ok, reply = muse_request(
                f"把下面 {len(batch)} 行工作狀態短語翻成{name},每行 10 個字以內、像進度提示那樣簡短"
                "(例如「Checking Google Docs」→「查看 Google 文件」)。只輸出翻譯,一行對一行,"
                "行數和順序都要一樣,不要編號、不要解釋、不要用任何工具:\n" + "\n".join(batch),
                wait=60, session_id=self.chat)
            lines = [line.strip().lstrip("-•0123456789. ") for line in reply.splitlines() if line.strip()] if ok else []
            with self.lock:
                self.pending -= set(batch)          # asked once; a bad answer is not asked again at once
                if len(lines) == len(batch):
                    self.words.setdefault(language, {}).update(
                        {english: drawable(line)[:24] for english, line in zip(batch, lines) if line})
                    try:
                        STATE.mkdir(parents=True, exist_ok=True)
                        self.FILE.write_text(json.dumps({"chat": self.chat, "words": self.words}, ensure_ascii=False),
                                             encoding="utf-8")
                    except OSError:
                        pass
                known = dict(self.words.get(language, {}))
            with _workers_lock:                     # the clones doing those things say it properly now
                for worker in _workers.values():
                    if worker.get("raw") in known:
                        worker["stage"] = known[worker["raw"]]
            screen.invalidate()


stage_words = StageWords()

WORKING_FLAG = Path("/tmp/musegadget/working")


def keep_working_flag() -> None:
    """While any task or helper is at work, keep a fresh flag file for stayon.sh,
    which then stops the stock UI turning the screen off: it takes Wi-Fi down a
    minute after it does, and that cuts the task off from Muse."""
    while True:
        try:
            with _workers_lock:
                busy = bool(_workers)
            if busy:
                WORKING_FLAG.parent.mkdir(parents=True, exist_ok=True)
                WORKING_FLAG.touch()
            elif WORKING_FLAG.exists():
                WORKING_FLAG.unlink()
        except OSError:
            pass
        time.sleep(10)


DESK_ORDER = (1, 2, 3, 0)           # the three work desks first, then the office's own


def _worker_begin(doc_id, title: str) -> None:
    """Seat a task at a desk: an empty one if there is one, else the one whose
    finished task has been lying there longest (that one stays in the computer)."""
    parked = documents.parked()
    with _workers_lock:
        taken = {w["slot"] for w in _workers.values()}
        free = [n for n in DESK_ORDER if n not in taken]
        slot = next((n for n in free if n not in parked), None)
        if slot is None and free:
            slot = min(free, key=lambda n: parked[n].get("updated", 0))
        _workers[doc_id] = {"slot": slot, "stage": "準備中", "title": title}
    if isinstance(doc_id, int):
        documents.set_desk(doc_id, slot)
    screen.invalidate()


def _worker_stage(doc_id, stage: str, raw: str = "") -> None:
    with _workers_lock:
        if doc_id in _workers and stage:
            _workers[doc_id].update(stage=stage, raw=raw)


def _worker_end(doc_id) -> None:
    with _workers_lock:
        _workers.pop(doc_id, None)
    screen.invalidate()


def _approval_text(payload) -> str:
    """What Muse is waiting to be allowed to do ("" when nothing is pending), from
    the approval cards the Muse app is showing: each card's question and details."""
    if not isinstance(payload, dict):
        return ""
    cards = []
    for pending in payload.get("pending_approvals") or []:
        if not isinstance(pending, dict):
            continue
        display = pending.get("display") if isinstance(pending.get("display"), dict) else {}
        question = display.get("permission_question") if isinstance(display.get("permission_question"), dict) else {}
        lines = [" ".join(str(question.get("text") or display.get("display_name") or "需要你的核准")
                          .replace("{assistant}", i18n.muse_name).split())[:120]]
        for row in (display.get("detail_rows") or [])[:5]:
            if isinstance(row, dict) and row.get("value"):
                lines.append(f"  {str(row.get('label') or '')[:16]}:{' '.join(str(row['value']).split())[:90]}")
        cards.append("\n".join(lines))
    return "\n".join(cards[:3])


def follow_stage(doc_id, session_id: str, stop: threading.Event) -> None:
    """Keep a running task's stage up to date from Muse's own status line for it
    (the agent.status events of the task's side chat)."""
    path = os.environ.get("MUSEGADGET_SOCKET") or "/tmp/musegadget/musegadget.sock"
    while not stop.is_set():
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.connect(path)
                sock.sendall(json.dumps({"op": "subscribe_chat", "session_id": session_id}).encode() + b"\n")
                pending = b""
                while not stop.is_set():
                    try:
                        data = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    pending += data
                    *lines, pending = pending.split(b"\n")
                    for line in lines:
                        record = json.loads(line)
                        if record.get("type") == "error":       # the chat does not exist yet
                            raise OSError(record.get("error"))
                        event = record.get("event") if record.get("type") == "chat_event" else None
                        if not isinstance(event, dict):
                            continue
                        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
                        if event.get("event") == "agent.status":
                            text, code = payload.get("activity_text"), payload.get("activity_code")
                            if code in ("idle", "online", ""):
                                continue
                            text = text.strip() if isinstance(text, str) else ""
                            # "is working", "is responding": Muse's line with nothing specific in it
                            general = STAGES.get(code, "工作中")
                            if not text or text.startswith("is "):
                                _worker_stage(doc_id, general)
                            else:
                                text = " ".join(text.split())
                                _worker_stage(doc_id, stage_words.show(text, general), raw=text)
                        elif event.get("event") in ("delta.message_start", "delta.text_append"):
                            _worker_stage(doc_id, "回覆中")
                        elif event.get("event") == "approvals.snapshot":
                            # Muse wants the owner's go-ahead for something. That is asked
                            # and answered in the Muse app, not through a gadget; what can
                            # be read of it is kept to show at the task's desk.
                            waiting = _approval_text(payload)
                            with _workers_lock:
                                worker = _workers.get(doc_id)
                                fresh = worker is not None and bool(waiting) and worker.get("approval") != waiting
                                if worker is not None:
                                    worker["approval"] = waiting
                                title = (worker or {}).get("title", "")
                            if fresh:           # she puts her hand up: the owner is told once
                                log("approval asked of the owner:", waiting.replace("\n", " | ")[:300])
                                post("system", f"做「{title}」的 NIKI 舉手了:有一步要你核准。走過去按 A 看是什麼。", title="辦公室")
                            screen.invalidate()
        except (OSError, ValueError):
            pass
        stop.wait(2)


PROJECT_LAYOUT = (
    "我的檔案用專案來管理:your_files 底下一個專案一個資料夾(2 到 8 個字的中文名稱),裡面固定是這幾樣:"
    "quest.md(任務:我交代的原話,以及之後每一次追加或修改的指示,都附日期)、"
    "research.md(研究:查到的資料、比較和來源)、"
    "log.md(紀錄:每次做了什麼、改了什麼,附日期)、"
    "summary.md(摘要:成果的重點,我會在 Brick 上讀它;有 Google 文件或空間的連結就列在最後)、"
    "Result/(成果:docx、xlsx、pptx、pdf 這些成品檔)。"
    "製作過程的檔案(.src 之類)不要放在專案資料夾裡。")

DRIVE_MIRROR = (
    "我的 Google 雲端硬碟也要照同樣的專案資料夾管理:在雲端硬碟最上層的「Niki 專案」資料夾(沒有就建一個)底下,"
    "替專案建同名的資料夾,放進 quest.md、research.md、log.md、summary.md,以及 Result/ 子資料夾和裡面的成品;"
    "已經上傳過的檔案用同一個檔案 ID 覆寫更新,不要多出重複的。你替這個專案建立的 Google 文件、試算表、簡報也搬進這個專案資料夾"
    "(不要用上傳去覆寫 Google 試算表)。只處理你替我建立的檔案:雲端硬碟裡其他的東西不要動,也不要刪除任何檔案。"
    "如果雲端硬碟這一步做不到或在等我核准,其餘照常完成,並在回覆裡告訴我哪一步沒做。")

NOTE_COPIES = (
    "專案的 quest.md、research.md、log.md、summary.md 另外在我 Brick 上各放一份副本給我讀:用 brick.cabinet 指令,"
    "action 用 note,project 填專案資料夾名稱,name 填檔名,text 直接填全文(純文字,不用 base64、不用分塊、不用算 SHA);"
    "全文超過 15000 字才分次送,第二次起加 append true。一次只送一個,等它回覆再送下一個;內容沒變的不用重送。"
    "不要用 file.write 寫這些副本。")

ITEM_FORMAT = (
    "每一項:key(完整路徑,例如 workspace/your_files/專案名/Result/檔名;空間用它的路徑;只存在 Google 的文件才用文件 ID)、"
    "title(12 個字以內)、kind(doc、sheet、slide、space、note、link 其中之一;.md 用 note)、"
    "summary(純文字:summary.md 填它的全文重點,600 字以內;其他檔案兩三句)、"
    "url(Google 文件、空間或其他能在手機瀏覽器打開的連結才填)。"
    "同一份內容同時有檔案和 Google 文件版的,只列檔案那一筆,把 Google 連結填在它的 url。"
    "製作過程的檔案、草稿、暫存檔不要列。")

CABINET_FORMAT = (
    "用 brick.cabinet 指令回報(action 用 sync;items 是完整清單,會取代檔案櫃原本的目錄)。"
    "每個專案列出它的 quest.md、research.md、log.md、summary.md 和 Result/ 裡的每個成品。" + ITEM_FORMAT +
    "檔案櫃的抽屜就是 your_files 底下真實的專案資料夾,Brick 直接從 key 的路徑讀出名稱,所以路徑要照實寫。"
    "還沒整理成專案的舊資料夾也照實列;proactive_messages 不要列。")

SYNC_PROMPT = (
    "我 Brick 上的檔案櫃要跟 Muse App 裡看到的檔案一模一樣:同樣的資料夾、同樣的檔案。請照實列出你的交付區"
    "(your_files)現在的資料夾和裡面的檔案,再加上空間(spaces)和你替我建立的 Google 文件、試算表、簡報。"
    "這次只是列清單:不要搬動或改名,不要順便檢查、比對或重傳雲端硬碟,也不要重寫 Brick 上的副本。" + CABINET_FORMAT +
    "這是背景工作:如果一定要用 brick.ask 問我,question 的開頭要加上「[sync]」。完成後用一句話回覆一共幾項。")

SORT_PROMPT = (
    "請把你的交付區(your_files)整理成專案。整理的結果我會同時在 Muse App 和 Brick 的檔案櫃看到,所以要真的建資料夾、搬檔案。"
    + PROJECT_LAYOUT +
    "已經是完整專案的不要動,也不要重做。還不是專案的每一組成果各成為一個專案:成品搬進 Result/(檔名改成看得懂的中文);"
    "quest.md、research.md、log.md、summary.md 缺的就依你手上的資料補寫(原始任務記不得就照成品內容寫,並註明是事後補的)。"
    "同一個主題反覆做的合併成一個專案。"
    "製作過程的檔案搬到 your_files 以外你找得到的地方。搬空的舊資料夾可以移除,除此之外不要刪除任何檔案;"
    "proactive_messages 不要動;空間和 Google 文件搬不進 your_files 的資料夾,把連結寫進所屬專案的 summary.md 就好,不要動它們的內容。"
    "只有這次動過的專案才需要:" + DRIVE_MIRROR + NOTE_COPIES +
    "整理完," + CABINET_FORMAT +
    "這是背景工作:如果一定要用 brick.ask 問我,question 的開頭要加上「[sort]」。完成後用一句話回覆整理成哪幾個專案。")

FILE_PROMPT = (
    "我把 Brick 辦公桌上做完的工作歸檔了:{tasks}。這幾件是舊工作,成果只有 Brick 上那份 Markdown(路徑附在後面),"
    "還沒有專案資料夾:請讀它,在 your_files 底下替每一件建一個專案。" + PROJECT_LAYOUT + DRIVE_MIRROR + NOTE_COPIES +
    "建好之後," + CABINET_FORMAT +
    "這是背景工作:如果一定要用 brick.ask 問我,question 的開頭要加上「[file]」。完成後用一句話回覆。")

REWORK_PROMPT = (
    "這段語音是我對檔案櫃裡的專案「{project}」(你那邊的 your_files/{project}/)口述的修改方向。"
    "請用 brick.doc_add 指令把它放回我 Brick 的辦公桌:title 是 12 個字以內的標題(說出這次要改什麼),"
    "body 是我口述的修改方向(整理成通順的文字,不要漏掉細節),project 填「{project}」。"
    "開好之後 Brick 會自動再把這件工作交給你執行,所以現在不要開始做,只回覆一句「已放回辦公桌:」加上標題。")

REDO_PROMPT = (
    "這段語音是我看過第 {id} 號工作「{title}」的成果之後說的:哪裡不滿意、要怎麼改。請照著重做,直接做完,不用再問我要不要開始。"
    "第一步先用 brick.doc_update 把這件工作的 title 改成這次要做的事(id 是 {id},title 12 個字以內,只給這兩項),"
    "我在 Brick 上看到的工作名稱才會是現在在做的,而不是上一次的。"
    "{where}把這次的指示加進 quest.md(附日期),修改成果,並更新 research.md、log.md 和 summary.md。\n")

ADD_PROMPT = (
    "這段語音是我對你正在做的第 {id} 號工作「{title}」追加的指示。如果它讓這件工作的重點變了,"
    "先用 brick.doc_update 把 title 改成現在要做的事(id 是 {id},title 12 個字以內,只給這兩項)。請把指示記進專案的 quest.md(附日期),"
    "照著調整手上的工作,不要另開新工作;全部做完一樣用 brick.doc_update 回報(id 是 {id})。")

TASK_ROUNDS = 4                     # times a task is asked after before the Brick stops waiting for its report
TASK_RETRY_S = 30                   # after an answer that did not arrive, before asking again

CONTINUE_PROMPT = (
    "第 {id} 號工作你還沒有用 brick.doc_update 回報完成(剛才的連線也可能中斷過)。還沒做完就接著做完,"
    "專案的檔案、Brick 上的副本和雲端硬碟都要到位;做完用 brick.doc_update 回報(id 是 {id},status 用 done,"
    "result 填 summary.md 的重點,project 填專案資料夾名稱),再用一兩句話回覆我。")

ADD_CHECK_PROMPT = (
    "我在第 {id} 號工作進行中追加過指示。請確認追加的部分都做完了(還沒就現在完成,並更新專案的 quest.md、log.md、"
    "summary.md 和成果),然後用 brick.doc_update 回報最新的結果(id 是 {id},status 用 done),再用一兩句話回覆我。")

FIND_PROMPT = (
    "這段語音是我想在檔案櫃裡找的檔案,也就是你那邊替我保存的檔案(交付區、空間、Google 文件)。"
    "請找出最符合的(最多 6 個,最像的排前面),用 brick.cabinet 指令(action 用 show,keys 是這些檔案的 key 清單)"
    "把它們列在我的 Brick 上讓我選;key 要用檔案櫃目錄裡的那一個,目錄裡沒有就先用 action sync 更新目錄。"
    "完全找不到就直接回覆一句話告訴我。回覆只要一句話。")

def keep_picture(picture, name: str) -> str:
    """A picture the Brick drew itself (a QR code), written where a message can carry it.
    One per name: the next QR code takes the place of the last."""
    PAGES.mkdir(parents=True, exist_ok=True)
    path = PAGES / f"{name}.png"
    picture.save(path)
    return str(path)


def keep_page(text: str, title: str) -> str:
    """A document Muse sent, kept on the Brick so it survives a closed screen and can
    be opened again from the message history. Only the last few are kept: they are
    things to read now, not a second filing cabinet."""
    PAGES.mkdir(parents=True, exist_ok=True)
    for stale in sorted(PAGES.glob("*.md"))[:-(PAGES_KEPT - 1)]:
        try:
            stale.unlink()
        except OSError:
            pass
    page = PAGES / f"{int(time.time() * 1000)}.md"
    # The title heads the document, but only when the words do not already open with one:
    # Muse usually sends a report that begins with its own "# ...", and two titles in a row
    # read like a mistake.
    head = f"# {title}\n\n" if title and not text.lstrip().startswith("#") else ""
    page.write_text(head + text, encoding="utf-8")
    return str(page)


CABINET_FILE = STATE / "cabinet.json"
BOARD_FILE = STATE / "board.json"
CABINET_KINDS = {"doc": "文件", "sheet": "試算表", "slide": "簡報", "space": "空間", "note": "筆記", "link": "連結"}


def cabinet_folder(key: str, kind: str) -> str:
    """The drawer a file belongs in: the real folder it sits in on Muse's side, read
    from its path, so the cabinet and the Muse app show the same folders. Spaces and
    Google files are not in any folder there; each kind gets a drawer of its own."""
    path = key.replace("\\", "/")
    if "your_files/" in path:
        parts = [part for part in path.split("your_files/", 1)[1].split("/") if part]
        return parts[0][:24] if len(parts) > 1 else "未分類"
    if kind == "space" or "ts-spaces/" in path:
        return "空間"
    return "Google 文件"


class Cabinet:
    """The filing cabinet: a catalogue of the files Muse keeps for the owner on its
    own side (its delivery folder, its spaces, the Google files it made). Muse is
    where the files live and the only one that can list them, so it sends the whole
    catalogue (brick.cabinet sync) and the Brick shows it: one set of files, not two."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: list = []
        self.synced = 0.0
        # What Muse last picked out for the owner to look at (brick.cabinet show), and when:
        # the page watches the stamp and puts the list up, as the office opened its menu.
        self.found: list = []
        self.found_at = 0.0
        try:
            saved = json.loads(CABINET_FILE.read_text(encoding="utf-8"))
            self.items, self.synced = list(saved.get("items") or []), float(saved.get("synced") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    NOTES = ("quest.md", "research.md", "log.md", "summary.md")
    notes_lock = threading.Lock()           # one note is written at a time, whoever asks

    def note(self, project, name, text, append=False) -> dict:
        """Keep a project note's text on the Brick, to be read here. Plain text in one
        piece: nothing to encode, split or check, so nothing to get wrong."""
        folder, name = project_name(project), str(name or "").strip()
        if not folder or folder.startswith("."):
            raise ValueError("project is required: the project's folder name")
        if name not in self.NOTES:
            raise ValueError(f"name must be one of {', '.join(self.NOTES)}")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text is required: the note's whole text, as plain text")
        if len(text) > 20000:
            raise ValueError("text is over 20000 characters: send the first part, then the rest with append true")
        path = PROJECT_COPIES / folder / name
        with self.notes_lock:
            before = ""
            if append:
                try:
                    before = path.read_text(encoding="utf-8")
                except OSError:
                    raise ValueError("nothing to append to: send the first part without append") from None
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name("." + name + ".tmp")
            tmp.write_text(before + text, encoding="utf-8")
            os.replace(tmp, path)
            size = len(before) + len(text)
        return {"ok": True, "project": folder, "name": name, "characters": size}

    def replace_project(self, project, items) -> dict:
        """One drawer's files, replaced; the rest of the catalogue stays as it is."""
        folder = project_name(project)
        if not folder:
            raise ValueError("project is required: the project's folder name")
        mine = [item for item in self._clean(items) if item["group"] == folder]
        if not mine:
            raise ValueError(f"none of those items is in your_files/{folder}/: give each file's real path as its key")
        with self.lock:
            self.items = [item for item in self.items if item["group"] != folder] + mine
            self._save()
        screen.invalidate()
        return {"ok": True, "project": folder, "files": len(mine)}

    def _save(self) -> None:
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            tmp = CABINET_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"synced": self.synced, "items": self.items}, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, CABINET_FILE)
        except OSError as err:
            log("could not save the cabinet:", err)

    def replace(self, items) -> dict:
        cleaned = self._clean(items)
        with self.lock:
            self.items, self.synced = cleaned, time.time()
            self._save()
        screen.invalidate()
        groups = {}
        for item in cleaned:
            groups[item["group"]] = groups.get(item["group"], 0) + 1
        return {"ok": True, "files": len(cleaned), "per_group": groups}

    def _clean(self, items) -> list:
        if not isinstance(items, list):
            raise ValueError("items must be a list of files: [{key, title, kind, summary, url}]")
        cleaned, seen = [], set()
        for item in items[:300]:
            if not isinstance(item, dict):
                raise ValueError("each item must be an object: {key, title, kind, summary, url}")
            key = " ".join(str(item.get("key") or "").split())[:300]
            if not key:
                raise ValueError("each item needs a key: the file's path on your side, or its Google id")
            if key in seen:
                continue
            seen.add(key)
            url = str(item.get("url") or "").strip()
            if url and not url.startswith(("https://", "http://")):
                raise ValueError("an item's url must start with https://")
            kind = str(item.get("kind") or "doc").strip().lower()
            cleaned.append({"key": key, "title": " ".join(str(item.get("title") or key.rsplit("/", 1)[-1]).split())[:60],
                            "kind": kind if kind in CABINET_KINDS else "doc",
                            "group": cabinet_folder(key, kind),
                            "summary": str(item.get("summary") or "").strip()[:800], "url": url[:600]})
        return cleaned

    def list(self) -> list:
        with self.lock:
            return [dict(item) for item in self.items]

    def pick(self, keys) -> list:
        if not isinstance(keys, list) or not keys:
            raise ValueError("keys is required: the keys of the files to list, the best match first")
        have = {item["key"]: item for item in self.list()}
        found = [have[k] for k in (" ".join(str(k).split()) for k in keys[:8]) if k in have]
        if not found:
            raise ValueError("none of those keys are in the cabinet's catalogue; sync it first")
        return found


cabinet = Cabinet()


CALENDAR_FILE = STATE / "calendar.json"


class Calendar:
    """The owner's calendar as the wall calendar shows it: the events of about three
    months, sent by Muse (brick.calendar sync), which is the one that can read
    the real calendar. Times are the owner's local time, without a zone."""

    STALE_S = 1800

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.events: list = []
        self.synced = 0.0
        try:
            saved = json.loads(CALENDAR_FILE.read_text(encoding="utf-8"))
            self.events, self.synced = list(saved.get("events") or []), float(saved.get("synced") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    @staticmethod
    def _when(value, what: str) -> str:
        from datetime import datetime
        text = str(value or "").strip().replace(" ", "T")[:16]
        if len(text) == 10:
            text += "T00:00"
        try:
            return datetime.strptime(text, "%Y-%m-%dT%H:%M").strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError(f"{what} must be local time as YYYY-MM-DDTHH:MM (no time zone), got {value!r}") from None

    def replace(self, events) -> dict:
        if not isinstance(events, list):
            raise ValueError("events must be the whole list: [{title, start, end, all_day, location}]")
        cleaned = []
        for event in events[:400]:
            if not isinstance(event, dict):
                raise ValueError("each event must be an object: {title, start, end, all_day, location}")
            title = drawable(" ".join(str(event.get("title") or "").split()))[:60]
            if not title:
                raise ValueError("each event needs a title")
            start = self._when(event.get("start"), "start")
            end = self._when(event.get("end") or event.get("start"), "end")
            cleaned.append({"title": title, "start": start, "end": max(start, end),
                            "all_day": bool(event.get("all_day")),
                            "location": drawable(" ".join(str(event.get("location") or "").split()))[:60]})
        cleaned.sort(key=lambda e: (e["start"], e["title"]))
        with self.lock:
            self.events, self.synced = cleaned, time.time()
            try:
                STATE.mkdir(parents=True, exist_ok=True)
                tmp = CALENDAR_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"synced": self.synced, "events": cleaned}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, CALENDAR_FILE)
            except OSError as err:
                log("could not save the calendar:", err)
        screen.invalidate()
        return {"ok": True, "events": len(cleaned)}

    def list(self) -> list:
        with self.lock:
            return [dict(event) for event in self.events]


calendar_book = Calendar()

CALENDAR_SYNC_PROMPT = (
    "我 Brick 辦公室牆上的行事曆要畫出我的行程。請讀我的行事曆(所有我有顯示的日曆),列出 {start} 到 {end} 之間的每一個行程,"
    "用 brick.calendar 指令回報(action 用 sync;events 是完整清單,會取代原本的):每一項 title、"
    "start 和 end(我的當地時間,格式 YYYY-MM-DDTHH:MM,不要帶時區)、all_day(整天的行程填 true,start 和 end 用當天日期)、"
    "location(沒有就不填)。重複的行程每一次都各列一筆。這次只是讀取,不要新增或修改任何行程。"
    "這是背景工作:如果一定要用 brick.ask 問我,question 的開頭要加上「[cal]」。完成後用一句話回覆一共幾個行程。")


def sync_calendar(quiet: bool = True) -> None:
    from datetime import date, timedelta
    today = date.today()
    start, end = today.replace(day=1) - timedelta(days=7), today + timedelta(days=75)
    ok, reply = run_assistant("cal", "更新行事曆", CALENDAR_SYNC_PROMPT.format(start=start.isoformat(), end=end.isoformat()))
    if not ok and reply:
        post("system", f"行事曆沒有更新成:{reply}", title="行事曆")
    elif ok and not quiet:
        post("system", reply, title="行事曆")


def calendar_command(body: dict) -> dict:
    action = str(body.get("action") or "").strip()
    if action == "sync":
        return calendar_book.replace(body.get("events"))
    if action in ("", "list"):
        return {"synced_at": calendar_book.synced, "events": calendar_book.list()}
    raise ValueError("action must be sync or list")


class Board:
    """The blackboard: the owner's goals in Muse, and the pieces of work Muse is
    keeping track of for the owner. They live with Muse, which sends the whole
    list (brick.board sync); the Brick shows it and takes changes by voice."""

    KINDS = ("goal", "tracking")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: list = []
        self.synced = 0.0
        try:
            saved = json.loads(BOARD_FILE.read_text(encoding="utf-8"))
            self.items, self.synced = list(saved.get("items") or []), float(saved.get("synced") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def replace(self, items) -> dict:
        if not isinstance(items, list):
            raise ValueError("items must be the whole list: [{id, title, kind, status, state, detail, parent}]")
        cleaned, seen = [], set()
        for item in items[:60]:
            if not isinstance(item, dict):
                raise ValueError("each item must be an object: {id, title, kind, status, state, detail, parent}")
            key, title = " ".join(str(item.get("id") or "").split())[:80], " ".join(str(item.get("title") or "").split())
            if not key or not title:
                raise ValueError("each item needs an id and a title")
            if key in seen:
                continue
            seen.add(key)
            kind, status = str(item.get("kind") or "goal").strip().lower(), str(item.get("status") or "active").strip().lower()
            cleaned.append({"id": key, "title": drawable(title)[:40],
                            "kind": kind if kind in self.KINDS else "goal",
                            "status": "completed" if status in ("completed", "done") else "active",
                            "state": drawable(str(item.get("state") or "").strip())[:200],
                            "detail": drawable(str(item.get("detail") or "").strip())[:800],
                            "parent": " ".join(str(item.get("parent") or "").split())[:80]})
        with self.lock:
            self.items, self.synced = cleaned, time.time()
            try:
                STATE.mkdir(parents=True, exist_ok=True)
                tmp = BOARD_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"synced": self.synced, "items": cleaned}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, BOARD_FILE)
            except OSError as err:
                log("could not save the blackboard:", err)
        screen.invalidate()
        return {"ok": True, "goals": sum(i["kind"] == "goal" for i in cleaned),
                "tracking": sum(i["kind"] == "tracking" for i in cleaned)}

    def list(self) -> list:
        with self.lock:
            return [dict(item) for item in self.items]


board = Board()

BOARD_FORMAT = (
    "用 brick.board 指令回報(action 用 sync;items 是完整清單,會取代黑板上原本的內容)。"
    "每一項:id(目標的 ID)、title(20 個字以內)、kind(goal:Muse App「目標」裡的目標;tracking:你替我追蹤的工作)、"
    "status(active 或 completed)、state(一行現況)、detail(兩三句說明,純文字)、parent(子目標才填上層目標的 ID)。"
    "已完成超過一個月的不用列。")

BOARD_SYNC_PROMPT = (
    "我 Brick 辦公室的黑板要寫上我在 Muse 的所有目標。請列出 Muse App「目標」裡的目標(user_goal),"
    "以及你替我追蹤的工作(tracking)。這次只是列清單,不要新增或修改任何目標。" + BOARD_FORMAT +
    "這是背景工作:如果一定要用 brick.ask 問我,question 的開頭要加上「[board]」。完成後用一句話回覆各有幾項。")

GOAL_PROMPT = (
    "這段語音是我站在 Brick 的黑板前對我的目標下的指示{about}:可能是新增一個目標、修改、記錄進度、標成完成或重新開啟。"
    "照著用你的目標工具處理(我說的是你替我追蹤的工作,就改那一項)。聽不出是哪一個目標、或內容不清楚時,用 brick.ask 問我。"
    "刪除目標一定要先用 brick.ask 跟我確認,我沒有明說要刪就改成標示完成。"
    "處理完," + BOARD_FORMAT + "最後只回覆一句話:做了什麼。")

CALENDAR_PROMPT = (
    "這段語音是我要登記到行事曆的事。聽出標題、日期、開始時間、長度(沒說就當一小時)、地點和要邀請的人。"
    "日期或時間聽不清楚,用 brick.ask 問我,一次問一件事。登記之前,用 brick.ask 把你聽到的給我看"
    "(question 寫成「標題|幾月幾日 星期幾 幾點到幾點」,選項:登記、不要);我選了「登記」才建立。"
    "跟現有行程撞期就在問題裡告訴我。不要替我邀請任何人,除非我在語音裡說了。最後只回覆一句話:登記了什麼、什麼時候。")


def sync_board(quiet: bool = False) -> None:
    ok, reply = run_assistant("board", "更新黑板", BOARD_SYNC_PROMPT)
    if not quiet and (ok or reply):
        post("system", reply if ok else f"黑板沒有更新成:{reply}", title="黑板")


def board_command(body: dict) -> dict:
    action = str(body.get("action") or "").strip()
    if action == "sync":
        return board.replace(body.get("items"))
    if action in ("", "list"):
        return {"synced_at": board.synced, "items": board.list()}
    raise ValueError("action must be sync or list")


def cabinet_command(body: dict) -> dict:
    action = str(body.get("action") or "").strip()
    if action == "sync":
        return cabinet.replace(body.get("items"))
    if action == "project":
        return cabinet.replace_project(body.get("project"), body.get("items"))
    if action == "note":
        return cabinet.note(body.get("project"), body.get("name"), body.get("text"), bool(body.get("append")))
    if action == "show":
        found = cabinet.pick(body.get("keys"))
        cabinet.found, cabinet.found_at = found, time.time()
        return {"ok": True, "shown_on_screen": looking(),
                "titles": [item["title"] for item in found]}
    if action in ("", "list"):
        return {"synced_at": cabinet.synced, "items": cabinet.list()}
    raise ValueError("action must be sync, project, note, show or list")


MAIL_TIDY_PROMPT = (
    "請當我的郵件助理,整理我信箱裡最近的未讀和還沒處理的信(最多 30 封)。"
    "這是背景工作:每次用 brick.ask 問我時,question 的開頭一定要加上「[mail]」這個記號。\n"
    "1. 每一封分到這四類之一:需要回覆、需要處理(付款、期限、要我確認的事)、僅供參考、電子報廣告。\n"
    "2. 用 brick.ask 在我的 Brick 上問我「要把分類套用成信箱標籤嗎?」,選項:套用標籤、先不要。"
    "我選「套用標籤」你才在信箱裡替這些信加上對應的標籤(標籤名稱就用上面的類別名)。"
    "除了加標籤以外,不要封存、刪除、標示已讀、退訂、轉寄或回信;沒有等到我的回答就當作「先不要」。\n"
    "已經帶有這四個標籤之一的信,是之前整理過的:不要重新分類,也不要再貼一次標籤;沒有新的信就直接回覆「沒有新的信要整理」。\n"
    "3. 最後回覆一份純文字報告(不要 Markdown、不要表格):第一行寫每一類各幾封、有沒有套用標籤;"
    "接著逐封列出「需要回覆」和「需要處理」的信:寄件人、主旨、一句話重點,有期限就寫出來。"
    "如果你現在連不到我的信箱,只要回覆一句話說明原因。")
MAIL_REPORT = STATE / "mail_report.json"


def run_assistant(key: str, title: str, prompt: str, wait: int = 300) -> tuple:
    """One of Niki's helpers doing a chore in the background (a side chat of its
    own), shown as a second Niki busy at the furniture the chore belongs to.
    Returns (ok, Muse's answer); (False, "") when that helper is already at it."""
    with _workers_lock:
        if key in _workers:
            return False, ""
        _workers[key] = {"slot": None, "stage": "準備中", "title": title}
    screen.invalidate()
    import uuid
    chat, done = str(uuid.uuid4()), threading.Event()
    threading.Thread(target=follow_stage, args=(key, chat, done), daemon=True).start()
    try:
        return muse_request(prompt, wait=wait, session_id=chat)
    finally:
        done.set()
        _worker_end(key)


def organize_documents() -> None:
    """Tidy the cabinet: Muse sorts the files it keeps into folders by subject, then sends the catalogue."""
    ok, reply = run_assistant("sort", "整理檔案", SORT_PROMPT, wait=TASK_WAIT_S)
    if ok or reply:
        post("system", reply if ok else f"檔案沒有整理成:{reply}", title="檔案櫃")


def sync_cabinet(quiet: bool = False) -> None:
    """Bring the cabinet up to date with the files on Muse's side."""
    ok, reply = run_assistant("sync", "同步檔案櫃", SYNC_PROMPT)
    if not quiet and (ok or reply):
        post("system", reply if ok else f"檔案櫃沒有同步成:{reply}", title="檔案櫃")


def file_documents(doc_ids: list) -> None:
    """Finished tasks leave the desk. A task that has a project is filed here and
    now: its files are on Muse's side already and its drawer is in the cabinet.
    Only an old task, whose work is a Markdown file on the Brick, needs Muse to
    make a project of it."""
    filed = []
    for doc_id in doc_ids:
        try:
            filed.append(documents.update(doc_id, filed=True))
        except ValueError:
            pass
    old = [d for d in filed if not d.get("project")]
    if len(old) < len(filed):
        post("system", f"歸檔好了,{len(filed) - len(old)} 件放回檔案櫃。", title="檔案櫃")
    if not old:
        return
    tasks = ";".join(
        f"第 {d['id']} 號「{d['title']}」(Brick 上的成果:"
        + ("、".join(o.get("path") or o.get("url") or "" for o in d.get("outputs") or []) or d.get("folder", "無")) + ")"
        for d in old)
    ok, reply = run_assistant(f"file{old[0]['id']}", "歸檔", FILE_PROMPT.format(tasks=tasks), wait=TASK_WAIT_S)
    if ok:
        post("system", reply, title="檔案櫃")
        return
    for document in old:                    # its work is only here: back on its desk
        try:
            documents.update(document["id"], filed=False)
        except ValueError:
            pass
    post("system", f"有 {len(old)} 件沒有歸檔成功,先留在辦公桌上:{reply or 'Niki 正在忙另一件歸檔'}", title="檔案櫃")


def tidy_mail() -> None:
    """Sort the mailbox: Muse reads the recent mail, groups it, and reports. The
    report is kept for the mailbox's menu."""
    ok, reply = run_assistant("mail", "整理郵件", MAIL_TIDY_PROMPT, wait=TASK_WAIT_S)
    if not ok and not reply:
        return
    if ok:
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            MAIL_REPORT.write_text(json.dumps({"time": time.time(), "text": reply}, ensure_ascii=False),
                                   encoding="utf-8")
        except OSError:
            pass
        first = reply.strip().splitlines()[0][:80] if reply.strip() else "整理好了。"
        post("system", f"{first}\n到郵筒選「上次整理結果」可以看完整報告。", title="郵筒")
    else:
        post("system", f"郵件沒有整理成:{reply}", title="郵筒")


def run_document(doc_id, voice: bytes | None = None) -> None:
    """Hand a task to Muse and record how it ends. With `voice`, a finished task is
    done again: the recording says what to change, and it goes to the chat the
    task was done in, where Muse still has all of it in mind."""
    document = documents.get(doc_id)
    if document is None or document["status"] == "working":
        return
    documents.update(doc_id, status="working", result="", filed=False)    # (again) on the desk
    project = document.get("project") or ""
    if project:
        where = (f"這是對既有專案「{project}」(your_files/{project}/)的修改,在原來的專案資料夾裡做,不要另建專案:"
                 "先把這次的修改方向加進 quest.md(附日期),再修改成果,並更新 research.md、log.md 和 summary.md。")
    else:
        where = "替這件工作在 your_files 底下建一個新的專案資料夾,先把我交代的內容寫進 quest.md,邊做邊記 research.md 和 log.md。"
    report = (
        "需要文件、試算表或簡報時,成品檔放在 Result/;另外建了 Google Docs、Sheets 或 Slides 的話把連結回報。"
        + NOTE_COPIES + DRIVE_MIRROR +
        "然後用 brick.cabinet 指令更新檔案櫃裡這個專案的抽屜:action 用 project,project 填專案資料夾名稱,"
        "items 是這個專案現在的檔案清單(四個 .md 和 Result/ 裡的每個成品)。" + ITEM_FORMAT + "\n"
        "順序很重要:成果做好並確認過 → 寫 summary.md → Brick 副本和雲端硬碟 → 更新抽屜 → 在 log.md 記上完成 → "
        "最後才用 brick.doc_update 回報。log.md 只記已經做完的事,還沒做完或還沒確認的不要寫成已完成;"
        "同一步不要重做第二遍。\n"
        f"這是背景工作:真的需要我決定才用 brick.ask 問我,而且 question 的開頭一定要加上「[task {doc_id}]」這個記號。"
        "我可能在你做的時候追加指示,收到就照著調整。\n"
        f"做完後用 brick.doc_update 指令回報:id 是 {doc_id};status 用 done(真的做不到才用 failed);"
        "result 填 summary.md 的重點(純文字,我在 Brick 上讀的就是它);project 填專案資料夾的名稱;"
        "outputs 只列能在手機瀏覽器打開的東西,每一項是 {title, url, kind},kind 用 gdoc、gsheet、gslide 或 link"
        "(Result/ 裡的檔案不用列,我會在檔案櫃和 Muse App 看到)。"
        "回報完再用一兩句話回覆我。")
    if voice is not None:
        in_project = (f"專案資料夾是 your_files/{project}/,在裡面改,不要另建專案:" if project
                      else "這件工作還沒有專案資料夾的話,先照下面的結構替它建一個:")
        prompt = REDO_PROMPT.format(id=doc_id, title=document["title"], where=in_project) + PROJECT_LAYOUT + "\n" + report
    else:
        prompt = (
            f"請完成我 Brick 辦公桌上第 {doc_id} 號工作,直接做完,不用再問我要不要開始。\n"
            f"標題:{document['title']}\n內容:{document['body']}\n"
            + PROJECT_LAYOUT + where + "\n" + report)
    # In the background: the task has a side chat of its own, so the owner can go
    # on talking with Niki in the main chat, and nothing is shown until it ends.
    # (Muse takes only a UUID as a side chat's name.) While it runs, a second
    # Niki sits at a desk in the office showing the stage Muse reports.
    import uuid
    chat, done = (voice is not None and document.get("chat")) or str(uuid.uuid4()), threading.Event()
    documents.set_chat(doc_id, chat)
    _worker_begin(doc_id, document["title"])
    with _workers_lock:
        _workers[doc_id].update(chat=chat, extras=0)        # where instructions added meanwhile go
    threading.Thread(target=follow_stage, args=(doc_id, chat, done), daemon=True).start()
    try:
        ok, reply = muse_request(prompt, voice, wait=TASK_WAIT_S, session_id=chat)
        handled = rounds = 0
        while rounds < TASK_ROUNDS:
            # The answer is not the end of the task until Muse has reported it with
            # brick.doc_update: what came back may be a remark made along the way,
            # the wait may have run out, or the connection may have dropped (Wi-Fi
            # sleeps with the screen). And instructions added meanwhile may not
            # have been reached yet. So ask again in the same chat, and stay at the
            # desk until the report is in.
            with _workers_lock:
                extras = _workers.get(doc_id, {}).get("extras", 0)
            current = documents.get(doc_id)
            if current is None or (current["status"] != "working" and extras <= handled):
                break
            rounds += 1
            if extras > handled:
                handled, follow = extras, ADD_CHECK_PROMPT
                documents.update(doc_id, status="working")
            else:
                follow = CONTINUE_PROMPT
            if not ok:
                log(f"task {doc_id}: no answer ({reply[:80]}); asking again")
                time.sleep(TASK_RETRY_S)
            ok, reply = muse_request(follow.format(id=doc_id), wait=TASK_WAIT_S, session_id=chat)
    finally:
        done.set()
        _worker_end(doc_id)
    current = documents.get(doc_id)
    if current and current["status"] == "working":
        # Asked several times, and still no report: not called done, since nobody
        # knows that it is. It stays on its desk, to be done again from there.
        said = f"她最後說的是:{reply}" if ok else f"最後一次沒有收到回覆({reply})"
        documents.update(doc_id, status="failed",
                         result=f"Niki 一直沒有回報這件工作做完了,所以不確定做到哪裡。{said}")
        post("system", f"「{document['title']}」沒有收到完成的回報,不確定做完了沒有。"
             "到它的桌子按 A,可以看專案檔案,或選「請NIKI重新修改」。", title="辦公桌")


def add_to_task(doc_id, voice: bytes, seconds: float) -> None:
    """Something the owner says to a task that is being worked on: it goes into
    that task's own chat at once, without waiting for an answer (the task's
    request is the one waiting there)."""
    with _workers_lock:
        worker = _workers.get(doc_id)
        chat, title = (worker or {}).get("chat"), (worker or {}).get("title", "")
        if chat:
            worker["extras"] = worker.get("extras", 0) + 1
    if not chat:
        post("system", "這件工作剛好做完了,追加的指示沒有送出。到辦公桌的電腦選「請NIKI重新修改」,或到檔案櫃選「請NIKI再次修改」。",
             title="辦公桌")
        return
    post("me", f"(對「{title}」追加指示 {seconds:.0f} 秒)")
    ok, detail = muse_request(ADD_PROMPT.format(id=doc_id, title=title), voice, wait=None, session_id=chat)
    if ok:
        post("system", f"追加的指示已經交給正在做「{title}」的 Niki。", title="辦公桌")
    else:
        with _workers_lock:
            if doc_id in _workers:
                _workers[doc_id]["extras"] = max(0, _workers[doc_id].get("extras", 1) - 1)
        post("system", f"追加的指示沒有送到:{detail}", title="辦公桌")


def qr_image(url: str):
    """A QR code for a link, to open on the phone: the Brick has no browser."""
    import segno
    rows = list(segno.make(url, error="m").matrix_iter(scale=1, border=3))
    scale = max(4, min(10, 380 // len(rows)))
    size = len(rows) * scale
    picture = Image.new("RGB", (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(picture)
    for y, row in enumerate(rows):
        for x, dark in enumerate(row):
            if dark:
                draw.rectangle((x * scale, y * scale, (x + 1) * scale - 1, (y + 1) * scale - 1), fill=(0, 0, 0))
    return picture


def readable_text(path: str) -> str:
    """The words of a file, for reading on the Brick's screen. Plain text is read
    as it is; Word, PowerPoint and Excel files (which are zip archives of XML)
    give up their text without the layout, pictures or charts."""
    import zipfile
    from xml.etree import ElementTree
    kind = path.lower().rsplit(".", 1)[-1] if "." in path else ""
    if kind not in ("docx", "pptx", "xlsx"):
        with open(path, "rb") as f:
            data = f.read(64000)
        if b"\0" in data[:2000]:
            raise ValueError("這種檔案在 Brick 上讀不了,請用成果裡的連結在手機上開")
        return data.decode("utf-8", "replace")

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    lines = []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if kind == "docx":
            root = ElementTree.fromstring(archive.read("word/document.xml"))
            for paragraph in root.iter():
                if local(paragraph.tag) == "p":
                    text = "".join(node.text or "" for node in paragraph.iter() if local(node.tag) == "t")
                    if text.strip():
                        lines.append(text)
        elif kind == "pptx":
            slides = sorted((n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")),
                            key=lambda n: int("".join(c for c in n.rsplit("/", 1)[-1] if c.isdigit()) or 0))
            for number, name in enumerate(slides, 1):
                lines.append(f"── 第 {number} 頁 ──")
                root = ElementTree.fromstring(archive.read(name))
                for paragraph in root.iter():
                    if local(paragraph.tag) == "p":
                        text = "".join(node.text or "" for node in paragraph.iter() if local(node.tag) == "t")
                        if text.strip():
                            lines.append(text)
        else:
            shared = []
            if "xl/sharedStrings.xml" in names:
                root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
                for item in root:
                    shared.append("".join(node.text or "" for node in item.iter() if local(node.tag) == "t"))
            sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            for number, name in enumerate(sheets, 1):
                if len(sheets) > 1:
                    lines.append(f"── 工作表 {number} ──")
                root = ElementTree.fromstring(archive.read(name))
                for row in root.iter():
                    if local(row.tag) != "row":
                        continue
                    cells = []
                    for cell in row:
                        value = next((node.text or "" for node in cell.iter() if local(node.tag) in ("v", "t")), "")
                        if cell.get("t") == "s" and value.isdigit() and int(value) < len(shared):
                            value = shared[int(value)]
                        cells.append(value)
                    if any(cells):
                        lines.append(" | ".join(cells))
    return "\n".join(lines) or "(這份檔案裡沒有文字)"


class Hooks:
    """What the office needs from the rest of brickd."""

    def documents(self) -> list:
        return documents.list()

    def run_document(self, doc_id) -> None:
        threading.Thread(target=run_document, args=(doc_id,), daemon=True).start()

    def delete_document(self, doc_id) -> None:
        documents.delete(doc_id)

    def file_documents(self, doc_ids: list) -> None:
        """File finished tasks: into the files Muse keeps, and so into the cabinet."""
        threading.Thread(target=file_documents, args=(list(doc_ids),), daemon=True).start()

    def paired(self) -> bool:
        return PAIRING_FILE.exists()

    def game_load(self) -> dict:
        try:
            saved = json.loads((STATE / "game_2048.json").read_text(encoding="utf-8"))
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def game_save(self, saved: dict) -> None:
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "game_2048.json").write_text(json.dumps(saved), encoding="utf-8")
        except OSError as exc:
            log(f"2048: could not keep the game: {exc}")

    def link_summary(self) -> str:
        return link_summary()

    def link_check(self) -> None:
        def run() -> None:
            notice(link_check())
        threading.Thread(target=run, daemon=True).start()

    def pairing_start(self) -> None:
        pairing.start()

    def pairing_cancel(self) -> None:
        pairing.cancel()

    def pairing_view(self) -> dict:
        return pairing.view()

    def unpair(self) -> None:
        threading.Thread(target=unpair, daemon=True).start()

    def settings(self) -> dict:
        return {"language": settings.language, "languages": dict(LANGUAGES), "autostart": settings.autostart()}

    def set_language(self, code: str) -> None:
        settings.set_language(code)
        i18n.set_language(code)
        _drawable.clear()
        screen.invalidate()

    def set_autostart(self, on: bool) -> None:
        settings.set_autostart(on)

    def calendar_events(self) -> list:
        return calendar_book.list()

    def calendar_synced(self) -> float:
        return calendar_book.synced

    def calendar_sync(self, only_if_stale: bool = False) -> None:
        if only_if_stale and time.time() - calendar_book.synced < Calendar.STALE_S:
            return
        threading.Thread(target=sync_calendar, daemon=True).start()

    def board_items(self) -> list:
        return board.list()

    def board_synced(self) -> float:
        return board.synced

    def board_sync(self) -> None:
        threading.Thread(target=sync_board, daemon=True).start()

    def cabinet_items(self) -> list:
        return cabinet.list()

    def cabinet_synced(self) -> float:
        return cabinet.synced

    def cabinet_sync(self) -> None:
        threading.Thread(target=sync_cabinet, daemon=True).start()

    def cabinet_text(self, item: dict) -> str:
        """A project note's whole text, from the copy Muse keeps on the Brick ("" if none)."""
        name = item["key"].replace("\\", "/").rsplit("/", 1)[-1]
        folder = project_name(item.get("group") or "")
        if not folder or not name.lower().endswith(".md") or name.startswith("."):
            return ""
        try:
            return (PROJECT_COPIES / folder / name).read_text(encoding="utf-8", errors="replace")[:60000].strip()
        except OSError:
            return ""

    def redo_document(self, doc_id) -> None:
        self.listen_now("redo", doc_id)

    def browse(self, url: str) -> bool:
        """Read a page in the WPE browser, full screen. False if it is not installed.

        Only one thing owns this display at a time, and MainUI is the one that hands it
        over: to run an app it leaves /tmp/cmd_to_run.sh behind and exits, and the loop in
        runtrimui.sh runs that script and then starts MainUI again. So we do exactly what
        MainUI does — close the Muse screen, leave the script, let MainUI go — and
        quitting the browser lands back on MainUI with nothing here disturbed. (The
        browser draws through DRM/KMS on the GPU, which this screen cannot share: see
        docs. Hence a hand-over rather than a window.)
        """
        if not BROWSER.exists():
            return False
        try:
            CMD_TO_RUN.write_text(f'#!/bin/sh\n{shlex.quote(str(BROWSER))} {shlex.quote(url)}\n', encoding="utf-8")
            CMD_TO_RUN.chmod(0o755)
        except OSError as err:
            log("could not hand the screen to the browser:", err)
            return False
        screen.closed.set()                 # stop drawing before the browser takes the display
        threading.Thread(target=self._leave_for_browser, daemon=True).start()
        return True

    @staticmethod
    def _leave_for_browser() -> None:
        time.sleep(0.7)                     # let the screen close and its last frame land
        subprocess.run(["killall", "-9", "MainUI"], check=False)   # it ignores a polite TERM

    def tv_watch_here(self, video: dict, start: float = 0.0) -> None:
        """Watch it on the Brick's own screen, picture and all, when the page asked for it.

        The browser and the video player both draw through DRM, and only one of them can
        have the display. So the browser is asked to quit (its launcher's loop ends with
        it and MainUI comes back), the Muse screen opens, and the video plays there the
        way it always has. When it ends the screen is handed back to the page, so the
        owner lands where they left off.
        """
        def run() -> None:
            leave_browser()
            threading.Thread(target=screen.run, daemon=True).start()
            time.sleep(1.0)                 # the screen takes the framebuffer first
            try:
                tv.play(video, start)
            except Exception as err:
                notice(f"電視播不出來:{str(err)[:120]}")
                return
            while tv.loading or tv.active:  # back to the page once it is over
                time.sleep(1.0)
            self.browse(UI_URL)

        threading.Thread(target=run, daemon=True).start()

    def arm_dictation(self) -> None:
        screen.dictation = True

    def listen_now(self, purpose: str, target=None) -> None:
        """Start recording at once, with no button held, for a menu item that asks
        for something spoken ("tv": what to watch; "task": a task for the cabinet).
        A sends it, B drops it. (Called with the screen's lock held.)"""
        if screen.recorder is not None or call.active():
            return
        try:
            screen.recorder = VoiceNote()
        except OSError as err:
            log("could not start recording:", err)
            notice("麥克風打不開。")
            return
        screen.dictation = purpose if purpose in VOICE_PURPOSES else True
        screen.voice_target = target        # the project to rework, or the task to add to
        screen.hands_free = purpose
        tv.send("listen on"); music.send("listen on")                # a video playing behind goes quiet

    def listening_for(self) -> str:
        return screen.hands_free or ""

    def open_output(self, output: dict) -> None:
        """Show one thing Muse made. It goes in as a message, which is what opens it: the
        page puts a picture up by itself and lays a document out as the browser would."""
        if output.get("url"):
            # The browser could open the link, but the owner usually wants it on the phone,
            # where they can keep it -- so the QR code it has always been.
            try:
                post("muse", f"用手機掃描就能開啟「{output['title']}」。",
                     image=keep_picture(qr_image(output["url"]), "qr"))
            except Exception as err:
                log("could not draw a QR code:", repr(err))
                post("muse", f"{output['title']}:{output['url']}")
            return
        path = output.get("path", "")
        try:
            if path.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                post("muse", output["title"], image=path)
            else:
                post("muse", output["title"],
                     document=keep_page(readable_text(path)[:MAX_PAGE_CHARS], output["title"]))
        except (OSError, ValueError) as err:
            notice(f"打不開 {path}:{err}")

    def quick_muse(self, prompt: str, label: str) -> None:
        """A small errand that needs no thought (the next song): sent to a chat kept
        for such errands, which answers in a few seconds because it carries none
        of the main chat's history and is asked for one step only."""
        threading.Thread(target=quick_say, args=(prompt, label), daemon=True).start()

    def ask_muse(self, prompt: str, label: str) -> None:
        threading.Thread(target=say, args=(prompt, label), daemon=True).start()

    def progress_text(self) -> str:
        if screen.busy:
            seconds = int(time.time() - last_request.get("started", time.time()))
            return f"我正在處理「{last_request.get('label', '')}」,已經 {seconds} 秒了。"
        if not last_request:
            return "目前沒有進行中的工作。從這台 Brick 還沒有交辦過事情。"
        ago = int((time.time() - last_request.get("finished", time.time())) // 60)
        result = "已完成" if last_request.get("ok") else "沒有成功"
        return f"目前沒有進行中的工作。上一件是「{last_request.get('label', '')}」,{result}({ago} 分鐘前)。"

    def call_state(self) -> str:
        return call.state()

    def call_seconds(self) -> float:
        return time.time() - call.started

    def unread(self) -> int:
        return inbox.unread

    def battery(self) -> dict:
        """The Brick's battery, read at most every 15 seconds (the office asks each frame)."""
        read_at, value = getattr(self, "_battery", (0.0, {}))
        if time.monotonic() - read_at > 15 or not value:
            value = battery()
            self._battery = (time.monotonic(), value)
        return value

    def organize(self) -> None:
        threading.Thread(target=organize_documents, daemon=True).start()

    def organizing(self, key: str = "sort") -> str:
        """The stage of a helper's chore ("sort": the cabinet, "mail": the mailbox), "" when idle."""
        with _workers_lock:
            return _workers[key]["stage"] if key in _workers else ""

    def tidy_mail(self) -> None:
        threading.Thread(target=tidy_mail, daemon=True).start()

    def mail_report(self) -> str:
        try:
            saved = json.loads(MAIL_REPORT.read_text(encoding="utf-8"))
            when = time.strftime("%m/%d %H:%M", time.localtime(saved["time"]))
            return f"【{when} 的整理結果】\n{saved['text']}"
        except (OSError, ValueError, KeyError):
            return ""

    def tv_results(self) -> tuple:
        return tv.query, list(tv.results)

    def tv_history(self) -> list:
        return list(tv.history)

    def tv_play(self, video: dict, start: float = 0.0, background: bool = False) -> None:
        def run() -> None:
            try:
                tv.play(video, start, background)
            except Exception as err:
                notice(f"電視播不出來:{str(err)[:120]}")
        threading.Thread(target=run, daemon=True).start()

    def tv_loading(self) -> str:
        return tv.loading

    def tv_preview(self):
        """The thumbnail of the video playing behind the office, when there is one."""
        now, preview = tv.now, tv.preview
        return preview[1] if now and preview and preview[0] == now["id"] else None

    def tv_background(self) -> str:
        """The title of the video playing behind the office, if one is."""
        return (tv.now or {}).get("title", "") if tv.active and tv.background else ""

    def arm_tv_search(self) -> None:
        screen.dictation = "tv"

    def jukebox_channels(self) -> list:
        return jukebox.channels()

    def jukebox_play(self, channel: dict) -> None:
        threading.Thread(target=music.stop, daemon=True).start()
        threading.Thread(target=jukebox.play, args=(channel,), daemon=True).start()

    def jukebox_stop(self) -> None:
        threading.Thread(target=jukebox.stop, daemon=True).start()
        threading.Thread(target=music.stop, daemon=True).start()

    def jukebox_state(self) -> dict:
        state, songs = jukebox.state(), music.state()
        if songs.get("song"):               # a song from YouTube is what the jukebox is playing
            mark = "‖ " if songs["paused"] else ""
            state.update(playing=True, title=f"{mark}YouTube {songs['number']}/{songs['of']}", now=songs["song"])
        elif songs.get("loading"):
            state.update(playing=True, title="YouTube", now=f"載入中:{songs['loading']}")
        return state

    def jukebox_volume(self, volume: int) -> int:
        volume = jukebox.set_volume(volume)
        music.set_volume(volume)
        return volume

    def music_state(self) -> dict:
        return music.state()

    def music_songs(self) -> tuple:
        return music.query, list(music.results), list(music.queue)

    def music_play(self, index: int, songs=None) -> None:
        def run() -> None:
            try:
                music.play(index, songs)
            except Exception as err:
                notice(f"這首歌播不出來:{str(err)[:120]}")
        threading.Thread(target=run, daemon=True).start()

    def music_pause(self) -> None:
        music.pause()

    def music_step(self, by: int) -> None:
        def run() -> None:
            try:
                music.step(by)
            except Exception as err:
                notice(f"這首歌播不出來:{str(err)[:120]}")
        threading.Thread(target=run, daemon=True).start()

    _level_history: list = []       # (time, speaker level) of the last half second

    def call_levels(self) -> tuple:
        """(speaker, microphone) loudness of the call, 0 to 1. The speaker's is
        what muse_call handed over about a third of a second ago: that is how
        long sound takes to come out, and the mouth should move with it."""
        try:
            with open("/tmp/musegadget/call_level", "rb") as f:
                data = f.read(2)
            out, mic = (data[0] / 255, data[1] / 255) if len(data) == 2 else (0.0, 0.0)
        except OSError:
            out, mic = 0.0, 0.0
        now = time.monotonic()
        history = Hooks._level_history
        history.append((now, out))
        while len(history) > 1 and history[1][0] <= now - 0.35:
            history.pop(0)
        return (history[0][1] if history[0][0] <= now - 0.3 else 0.0), mic

    def workers(self) -> list:
        """The background tasks that have a desk: [{slot, id, title, stage, asking}]."""
        with _workers_lock:
            return sorted(({"id": doc_id, "slot": w["slot"], "stage": w["stage"], "title": w["title"],
                            "asking": "ask" in w or bool(w.get("approval")), "approval": w.get("approval", "")}
                           for doc_id, w in _workers.items() if w["slot"] is not None),
                          key=lambda w: w["slot"])

    def desks(self) -> dict:
        """The finished tasks lying on the work desks: {desk: {id, title, status}}."""
        return {slot: {"id": d["id"], "title": d["title"], "status": d["status"]}
                for slot, d in documents.parked().items()}

    HELPER_PLACES = {"sort": "cabinet", "sync": "cabinet", "file": "cabinet", "mail": "mailbox", "board": "blackboard", "cal": "calendar"}

    @classmethod
    def _helper_place(cls, key):
        """The furniture a helper works at ("file12" is the filing of task 12), or None."""
        if not isinstance(key, str):
            return None
        return cls.HELPER_PLACES.get("file" if key.startswith("file") else key)

    def helpers(self) -> list:
        """Niki's helpers at work beside a piece of furniture: [{key, kind, title, stage, asking}]."""
        with _workers_lock:
            return [{"key": key, "kind": self._helper_place(key), "title": w["title"], "stage": w["stage"],
                     "asking": "ask" in w or bool(w.get("approval")), "approval": w.get("approval", "")}
                    for key, w in _workers.items() if self._helper_place(key)]

    def open_ask(self, key) -> bool:
        """The owner came over to a helper with a question: put it on the screen.
        (Called with the screen's lock held.)"""
        with _workers_lock:
            ask = (_workers.get(key) or {}).pop("ask", None)
        if ask is None:
            return False
        screen.asks.insert(0, ask)
        screen.menu_index = 0
        return True

    def busy_text(self) -> str:
        return screen.busy

    def current_ask(self):
        return screen.asks[0] if screen.asks else None

    def answer_ask(self, index) -> None:
        screen._answer(index)

    @staticmethod
    def answer_worker(key, index) -> bool:
        """Answer the question one of the background tasks is holding, which the owner
        walks over to. True if it was still waiting."""
        with _workers_lock:
            worker = _workers.get(key if not str(key).isdigit() else int(key))
            ask = worker.pop("ask", None) if worker else None
        if ask is None:
            return False
        ask["answer"] = index
        ask["event"].set()
        return True


hooks = Hooks()
last_request: dict = {}


# -- The Muse screen ------------------------------------------------------------

class Screen:
    def __init__(self, inbox: Inbox) -> None:
        self.inbox = inbox
        self.fb: Framebuffer | None = None
        self.font_path = next((p for p in FONT_PATHS if os.path.exists(p)), None)
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}
        self.foreground = False
        self.closed = threading.Event()
        self.dirty = threading.Event()
        self.lock = threading.RLock()
        self.scroll = 0                 # pixels scrolled up from the newest message
        self.menu: list[str] | None = None
        self.menu_title = ""
        self.menu_index = 0
        self.menu_done = None           # callback(index or None)
        self.busy = ""                  # "Muse is thinking" line
        self.asks: list[dict] = []      # questions waiting for an answer
        self.hat = (0, 0)               # the d-pad, as it is held now
        self.stick = (0, 0)             # the left stick
        self.stick_zone = 0             # -1 up, 1 down: for moving through menus
        self.y_down_at = None
        self.y_last_tap = 0.0
        self.recorder: VoiceNote | None = None
        self.dictation = False          # the next voice note becomes a document
        self.hands_free = ""            # recording with no button held: "tv" or "task"
        self._image_cache: dict[str, Image.Image] = {}

    # Fonts and text layout.

    def font(self, size: int):
        if size not in self._fonts:
            self._fonts[size] = (ImageFont.truetype(self.font_path, size) if self.font_path
                                 else ImageFont.load_default())
        return self._fonts[size]

    def wrap(self, text: str, font, width: int) -> list[str]:
        lines = []
        for paragraph in text.replace("\r", "").split("\n"):
            line = ""
            for word in self._tokens(paragraph):
                if font.getlength(line + word) <= width:
                    line += word
                    continue
                if line:
                    lines.append(line.rstrip())
                    line = ""
                word = word.lstrip() if not line else word
                while font.getlength(word) > width:     # a word longer than the line
                    cut = 1
                    while cut < len(word) and font.getlength(word[:cut + 1]) <= width:
                        cut += 1
                    lines.append(word[:cut])
                    word = word[cut:]
                line = word
            lines.append(line.rstrip())
        return lines

    @staticmethod
    def _tokens(text: str):
        """Latin words stay whole; CJK characters break anywhere."""
        word = ""
        for ch in text:
            if ord(ch) > 0x2E7F or ch == " ":
                if word:
                    yield word
                    word = ""
                yield ch
            else:
                word += ch
        if word:
            yield word

    # Drawing.

    def render(self) -> Image.Image:
        with self.lock:
            image = Image.new("RGB", (W, H), BG)
            draw = ImageDraw.Draw(image)
            self._draw_feed(image, draw)
            self._draw_header(draw)
            self._draw_footer(draw)
            if self.asks:
                self._draw_menu(draw, self.asks[0]["question"], self.asks[0]["options"], WARN)
            elif self.menu is not None:
                self._draw_menu(draw, self.menu_title, self.menu, ACCENT)
            return image

    def _draw_header(self, draw) -> None:
        draw.rectangle((0, 0, W, 64), fill=PANEL)
        draw.text((28, 14), "Muse", font=self.font(32), fill=ACCENT)
        power = battery()
        right = time.strftime("%H:%M")
        if power["percent"] >= 0:
            right = f"{'充電中 ' if power['usb_power'] else ''}{power['percent']}%   {right}"
        font = self.font(26)
        draw.text((W - 28 - font.getlength(right), 18), right, font=font, fill=DIM)

    def _draw_footer(self, draw) -> None:
        draw.rectangle((0, H - 52, W, H), fill=PANEL)
        state = call.state()
        if self.asks or self.menu is not None:
            hint = "↑↓ 選擇    A 確定    B 取消"
        elif state != "idle":
            hint = "Y 掛斷"
        else:
            hint = "A 快速回覆   Y 通話   ↑↓ 捲動   X 清除   SELECT 辦公室   B 離開"
        hint, hint_font = T(hint), self.font(24)
        while len(hint) > 8 and hint_font.getlength(hint) > W - 56:
            hint = hint[:-2] + "…"
        draw.text((28, H - 42), hint, font=hint_font, fill=DIM)
        if state != "idle":
            seconds = int(time.time() - call.started)
            banner = f"{T(Call.LABELS[state])}   {seconds // 60}:{seconds % 60:02d}"
            font = self.font(28)
            color = ACCENT if state == "speaking" else WARN if state == "connecting" else (120, 220, 150)
            x = W - 28 - font.getlength(banner)
            draw.ellipse((x - 34, H - 36, x - 14, H - 16), fill=color)
            draw.text((x, H - 45), banner, font=font, fill=color)
            return
        if self.busy:
            font = self.font(24)
            busy = T(self.busy)
            draw.text((W - 28 - font.getlength(busy), H - 42), busy, font=font, fill=WARN)

    def _draw_feed(self, image, draw) -> None:
        font, small = self.font(30), self.font(20)
        top, bottom = 76, H - 64
        width = W - 2 * 28 - 2 * 20 - 120
        with self.inbox.lock:
            messages = list(self.inbox.messages)
        if not messages:
            text = T("還沒有訊息。按 A 跟 Muse 說話。")
            draw.text(((W - font.getlength(text)) / 2, H / 2 - 20), text, font=font, fill=DIM)
            return
        # Lay out bottom-up from the newest message.
        y = bottom + self.scroll
        total = 0
        for message in reversed(messages):
            mine = message["role"] == "me"
            picture = self._picture(message.get("image")) if message.get("image") else None
            # (the Brick's own notes are kept as written, and shown in the owner's language)
            lines = self.wrap(T(message.get("text") or ""), font, width) if message.get("text") else []
            title = T(message.get("title") or "")
            body_h = len(lines) * 40 + (picture.height + 12 if picture else 0) + (30 if title else 0)
            box_h = body_h + 2 * 14
            box_w = max([font.getlength(line) for line in lines]
                        + [picture.width if picture else 0, small.getlength(title) if title else 0, 60]) + 40
            y -= box_h + 34
            total += box_h + 34
            if y > bottom or y + box_h + 34 < top:
                continue
            x = W - 28 - box_w if mine else 28
            draw.rounded_rectangle((x, y, x + box_w, y + box_h), radius=16, fill=ME if mine else MUSE)
            cy = y + 14
            if title:
                draw.text((x + 20, cy), title, font=small, fill=ACCENT)
                cy += 30
            if picture:
                image.paste(picture, (int(x + 20), int(cy)))
                cy += picture.height + 12
            for line in lines:
                draw.text((x + 20, cy), line, font=font, fill=TEXT)
                cy += 40
            stamp = time.strftime("%H:%M", time.localtime(message.get("time", 0)))
            draw.text((x + box_w - small.getlength(stamp) if mine else x, y + box_h + 4),
                      stamp, font=small, fill=DIM)
        self._max_scroll = max(0, total - (bottom - top))
        # Keep the header and footer areas clean where bubbles overflowed.
        draw.rectangle((0, 64, W, top - 1), fill=BG)
        draw.rectangle((0, bottom + 1, W, H - 52), fill=BG)

    _max_scroll = 0

    def _picture(self, path: str):
        if path not in self._image_cache:
            try:
                picture = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
                picture.thumbnail((W - 200, 440))
            except Exception as err:
                log("can't show", path, err)
                picture = None
            self._image_cache[path] = picture
        return self._image_cache[path]

    def _draw_menu(self, draw, title: str, options: list[str], color) -> None:
        font, title_font = self.font(30), self.font(28)
        title, options = T(title), [T(option) for option in options]
        title_lines = self.wrap(title, title_font, W - 240) if title else []
        row = 58
        height = len(title_lines) * 38 + len(options) * row + 56
        x0, x1 = 80, W - 80
        y0 = max(70, (H - height) // 2)
        draw.rounded_rectangle((x0, y0, x1, y0 + height), radius=20, fill=PANEL, outline=color, width=3)
        y = y0 + 22
        for line in title_lines:
            draw.text((x0 + 32, y), line, font=title_font, fill=color)
            y += 38
        y += 10
        for i, option in enumerate(options):
            if i == self.menu_index:
                draw.rounded_rectangle((x0 + 18, y, x1 - 18, y + row - 8), radius=12, fill=ME)
            label = option
            while font.getlength(label) > x1 - x0 - 80 and len(label) > 1:
                label = label[:-2] + "…"
            draw.text((x0 + 36, y + 6), label, font=font, fill=TEXT)
            y += row

    # Behaviour.

    def invalidate(self) -> None:
        self.dirty.set()

    def run(self) -> None:
        """Show the screen until the person leaves it. Blocks.

        The interface proper is a page in the browser now (`web/`, served under /app/); what
        is left here is the Brick's own screen, drawn straight to /dev/fb0: the messages as
        they come in, and a question from Muse to answer. It is what there is when there is
        no browser, and what a video is watched over.
        """
        with self.lock:
            if self.foreground:
                return
            if self.fb is None:
                self.fb = Framebuffer()
            self.foreground = True
            self.scroll = 0
            self.menu = None
            self.menu_index = 0
            self.closed.clear()
            self.inbox.unread = 0
            self.hat, self.stick, self.recorder, self.y_down_at = (0, 0), (0, 0), None, None
            self.hands_free = ""
        self.inbox.save()
        led(effect="off", cycles=0)
        log("Muse screen opened")
        threading.Thread(target=reconnect_now, daemon=True).start()
        threading.Thread(target=tv.warm, daemon=True).start()
        last_minute = None
        last = time.monotonic()
        tv_was_on = False
        try:
            self.dirty.set()
            while not self.closed.is_set():
                if tv.on_screen:                    # the player has the screen
                    tv_was_on = True
                    recorder = self.recorder
                    if recorder is not None and recorder.seconds() >= VoiceNote.MAX_S:
                        self.tv_talk(False)         # as long as one note may be
                    time.sleep(0.1)
                    last = time.monotonic()
                    continue
                if tv_was_on:                       # ... and gave it back: draw everything again
                    tv_was_on = False
                    self.hat, self.stick = (0, 0), (0, 0)
                    if self.recorder is not None:   # the video ended while Y was held
                        self.recorder.cancel()
                        self.recorder, self.y_down_at = None, None
                    self.dirty.set()
                self.voice_tick()
                last = time.monotonic()
                minute = time.strftime("%H:%M")
                in_call = call.active()
                if self.dirty.wait(0.3 if in_call else 1.0) or minute != last_minute or in_call:
                    self.dirty.clear()
                    last_minute = minute
                    try:
                        self.fb.show(self.render())
                    except Exception as err:
                        log("draw failed:", repr(err))
        finally:
            with self.lock:
                self.foreground = False
            log("Muse screen closed")
            if self.recorder is not None:
                self.recorder.cancel()
                self.recorder = None
            if call.active():
                threading.Thread(target=call.stop, daemon=True).start()
            if tv.active:
                threading.Thread(target=tv.stop, daemon=True).start()

    def open_menu(self, title: str, options: list[str], done) -> None:
        with self.lock:
            self.menu, self.menu_title, self.menu_index, self.menu_done = options, title, 0, done
        self.invalidate()

    def held_direction(self):
        """The direction being held: the d-pad first, else the left stick."""
        for x, y, limit in ((*self.hat, 0), (*self.stick, 16000)):
            if abs(x) > limit or abs(y) > limit:
                if abs(x) >= abs(y):
                    return "left" if x < 0 else "right"
                return "up" if y < 0 else "down"
        return None

    def event(self, kind: int, code: int, value: int) -> None:
        """One input event (evdev). Routes it to the office or the chat view."""
        if self.foreground and tv.active and kind == EV_KEY and code in (KEY_F1, KEY_F2):
            if value == 1:                              # Fn: the video to the background, or back
                threading.Thread(target=tv.to_background, args=(not tv.background,), daemon=True).start()
            return
        if self.foreground and tv.on_screen:         # a video is on: the buttons are its remote
            if kind == EV_ABS and code == ABS_HAT0X:        # held: the position keeps moving
                tv.key("left" if value < 0 else "right" if value > 0 else "release")
            elif kind == EV_ABS and code == ABS_HAT0Y and value:
                tv.key("up" if value < 0 else "down")
            elif kind != EV_ABS and code == BTN_Y and value in (0, 1):
                self.tv_talk(value == 1)
            elif kind != EV_ABS and value == 1:
                name = {BTN_A: "A", BTN_B: "B", BTN_X: "X", BTN_L1: "L1", BTN_R1: "R1", BTN_MENU: "B"}.get(code)
                if name:
                    tv.key(name)
            return
        with self.lock:
            if not self.foreground:
                return
            if kind == EV_ABS:
                step = None
                if code == ABS_HAT0X:
                    self.hat = (value, self.hat[1])
                elif code == ABS_HAT0Y:
                    self.hat = (self.hat[0], value)
                    step = "up" if value < 0 else "down" if value > 0 else None
                elif code == 0:
                    self.stick = (value, self.stick[1])
                elif code == 1:
                    self.stick = (self.stick[0], value)
                    zone = -1 if value < -20000 else 1 if value > 20000 else 0
                    if zone != self.stick_zone:
                        self.stick_zone = zone
                        step = "up" if zone < 0 else "down" if zone > 0 else None
                if step:
                    self.key(step)
                return
            if kind != EV_KEY or value not in (0, 1):
                return
            down = value == 1
            if self.hands_free and code in (BTN_A, BTN_B, BTN_Y):
                if down:                            # A (or Y) sends what was said, B drops it
                    recorder, self.recorder, self.hands_free = self.recorder, None, ""
                    tv.send("listen off"); music.send("listen off")
                    if recorder is not None and code == BTN_B:
                        recorder.cancel()
                        self.dictation = False
                    elif recorder is not None:
                        threading.Thread(target=send_voice_note, args=(recorder,), daemon=True).start()
            elif code == BTN_Y:
                self.y_event(down)
            elif code == BTN_MENU and down:
                self.closed.set()
            elif down:
                self.key(code)

    def tv_talk(self, down: bool) -> None:
        """Y while a video plays: hold to tell Niki something (to change what is on)."""
        now = time.monotonic()
        with self.lock:
            if down:
                if self.recorder is None and not call.active():
                    tv.send("listen on"); music.send("listen on")            # the video waits, so its sound is not recorded
                    tv.send("text 聆聽中… 放開 Y 送出")
                    self.y_down_at = now
                    try:
                        self.recorder = VoiceNote()
                    except OSError as err:
                        log("could not start recording:", err)
                        tv.send("listen off"); music.send("listen off")
                return
            recorder, self.recorder = self.recorder, None
            self.y_down_at = None
        if recorder is not None:
            threading.Thread(target=tv_voice, args=(recorder,), daemon=True).start()

    def y_event(self, down: bool) -> None:
        """Y on the Brick's own screen: hold to record a voice note, double-tap for a call."""
        now = time.monotonic()
        if down:
            self.y_down_at = now
            if not (self.asks or self.busy) and not call.active() and self.recorder is None:
                try:
                    self.recorder = VoiceNote()     # from the first instant, so no word is clipped
                    tv.send("listen on"); music.send("listen on")            # a video in the background goes quiet meanwhile
                except OSError as err:
                    log("could not start recording:", err)
            return
        held = now - (self.y_down_at or now)
        self.y_down_at = None
        recorder, self.recorder = self.recorder, None
        tv.send("listen off"); music.send("listen off")
        if held < 0.3:                              # a tap
            if recorder is not None:
                recorder.cancel()
            if now - self.y_last_tap < 0.6:
                self.y_last_tap = 0.0
                threading.Thread(target=call.stop if call.active() else call.start, daemon=True).start()
            else:
                self.y_last_tap = now
        elif recorder is not None:
            threading.Thread(target=send_voice_note, args=(recorder,), daemon=True).start()

    def voice_tick(self) -> None:
        with self.lock:
            recorder = self.recorder
            if recorder is None or (self.y_down_at is None and not self.hands_free):
                return
            if recorder.seconds() >= VoiceNote.MAX_S:   # as long as one note may be
                tv.send("listen off"); music.send("listen off")
                self.recorder, self.y_down_at, self.hands_free = None, None, ""
                threading.Thread(target=send_voice_note, args=(recorder,), daemon=True).start()

    def key(self, code: int) -> None:
        """A button went down in the chat view (evdev codes; the d-pad is 'up'/'down')."""
        with self.lock:
            if not self.foreground:
                return
            if self.asks:
                options = self.asks[0]["options"]
                if code in ("up", "down"):
                    self.menu_index = (self.menu_index + (1 if code == "down" else -1)) % len(options)
                elif code == BTN_A:
                    self._answer(self.menu_index)
                elif code == BTN_B:
                    self._answer(None)
            elif self.menu is not None:
                if code in ("up", "down"):
                    self.menu_index = (self.menu_index + (1 if code == "down" else -1)) % len(self.menu)
                elif code in (BTN_A, BTN_B):
                    done, index = self.menu_done, self.menu_index if code == BTN_A else None
                    self.menu = None
                    self.menu_index = 0
                    if done:
                        threading.Thread(target=done, args=(index,), daemon=True).start()
            elif code == BTN_Y:
                threading.Thread(target=call.stop if call.active() else call.start, daemon=True).start()
            elif code == "up":
                self.scroll = min(self.scroll + 160, self._max_scroll)
            elif code == "down":
                self.scroll = max(self.scroll - 160, 0)
            elif code == BTN_A:
                replies = quick_replies()
                self.open_menu("跟 Muse 說", replies, lambda i: i is not None and say(replies[i]))
            elif code == BTN_X:
                self.open_menu("清除所有訊息?", ["不要", "清除"], lambda i: i == 1 and clear())
            elif code in (BTN_B, BTN_MENU):
                self.closed.set()
        self.invalidate()

    def _answer(self, index) -> None:
        ask = self.asks.pop(0)
        ask["answer"] = index
        ask["event"].set()
        self.menu_index = 0

    def ask(self, question: str, options: list[str], timeout_s: float) -> dict:
        ask = {"question": question, "options": options, "event": threading.Event(), "answer": None}
        # A question from a background task ("[mail] ...", "[task 7] ...") waits with
        # that task's Niki in the office: the owner walks over and presses A for it,
        # so it does not cut into whatever is on the screen.
        tag = re.match(r"\s*\[(?:task\s*)?(\w+)\]\s*", question)
        held = None
        if tag:
            ask["question"] = question = question[tag.end():] or question
            key = int(tag.group(1)) if tag.group(1).isdigit() else tag.group(1)
            with _workers_lock:
                if key == "file":               # the filing going on, whichever task it is for
                    key = next((k for k in _workers if isinstance(k, str) and k.startswith("file")), key)
                worker = _workers.get(key)
                if worker is not None and looking() and not tv.on_screen:
                    worker["ask"] = ask
                    held = (key, worker["title"])
        if held:
            timeout_s = max(timeout_s, 240)
            post("system", f"「{held[1]}」的 Niki 有問題要問你,走過去按 A。", title="")
            answered = ask["event"].wait(timeout_s)
            with _workers_lock:
                if held[0] in _workers and _workers[held[0]].get("ask") is ask:
                    _workers[held[0]].pop("ask", None)
            with self.lock:
                if ask in self.asks:
                    self.asks.remove(ask)
                    self.menu_index = 0
            self.invalidate()
            if not answered:
                return {"answered": False, "reason": "timeout", "screen_was_open": True,
                        "note": "the owner did not walk over to answer in time"}
            if ask["answer"] is None:
                return {"answered": False, "reason": "dismissed"}
            return {"answered": True, "index": ask["answer"], "answer": options[ask["answer"]]}
        with self.lock:
            self.asks.append(ask)
            if len(self.asks) == 1:
                self.menu_index = 0
            foreground = self.foreground
        if foreground:
            self.invalidate()
        elif not ui_open():             # the page puts a question up by itself
            notify()
        answered = ask["event"].wait(timeout_s)
        with self.lock:
            if ask in self.asks:
                self.asks.remove(ask)
                self.menu_index = 0
        self.invalidate()
        if not answered:
            return {"answered": False, "reason": "timeout",
                    "screen_was_open": foreground}
        if ask["answer"] is None:
            return {"answered": False, "reason": "dismissed"}
        return {"answered": True, "index": ask["answer"], "answer": options[ask["answer"]]}


inbox = Inbox()
screen = Screen(inbox)


def quick_replies() -> list[str]:
    try:
        replies = json.loads(QUICK_REPLIES.read_text(encoding="utf-8"))
        if isinstance(replies, list) and replies and all(isinstance(r, str) and r for r in replies):
            return replies[:8]
    except (OSError, ValueError):
        pass
    return DEFAULT_QUICK_REPLIES


def notify() -> None:
    try:
        led(effect="blink", cycles=5)
        rumble(180)
    except OSError as err:
        log("notify failed:", err)


def post(role: str, text: str = "", notify_person: bool = True, **extra) -> dict:
    """Add a message; draw it, or signal it if the screen is closed."""
    inbox.add(role, text, **extra)
    with screen.lock:
        foreground = screen.foreground
        screen.scroll = 0
    # The page in the browser is a screen in front too: it has NIKI say what arrives where
    # she stands. So it is not unread, and there is nothing to blink about.
    watching = foreground or ui_open()
    if not watching and role != "me":
        with screen.lock:
            inbox.unread += 1
    inbox.save()
    if foreground:
        if role != "me" and tv.on_screen:
            over_a_video({"role": role, "text": text, **extra})
        screen.invalidate()
    elif notify_person and role != "me" and not watching:
        notify()
    return {"screen_open": watching, "unread": inbox.unread}


def notice(text: str) -> None:
    """Something the Brick itself has to say about what just happened -- a video that would
    not play, a microphone that would not open. It goes wherever the owner is looking, and
    it stays in the messages, which is more than the office's own line ever did: that was
    gone with the next button. Nothing blinks: they are standing right there."""
    post("system", text, notify_person=False)


def over_a_video(message: dict) -> None:
    """A message arriving while a video is playing: the words go over it for a moment,
    rather than waiting to be pressed through afterwards. They stay in the messages."""
    text = message.get("text") or ""
    if message.get("title"):
        text = f"\u3010{message['title']}\u3011{text}"
    if not text or tv.menu is not None:
        return
    words = drawable(text)[:84]
    tv.send("text " + "\\n".join(words[i:i + 28] for i in range(0, len(words), 28)))


def clear() -> None:
    with inbox.lock:
        inbox.messages.clear()
        inbox.unread = 0
    inbox.save()
    screen.invalidate()


def muse_request(message: str, voice: bytes | None = None, wait: int | None = REPLY_WAIT_S,
                 session_id: str | None = None) -> tuple:
    """Send a message (or a voice note) to Muse through the musegadget service and
    wait for the answer. Returns (ok, text). `session_id` names a side chat:
    Muse works there apart from the main chat, which stays free to talk in."""
    request = {"message": i18n.named(message) + settings.language_note()}      # (the prompts call her Niki)
    if wait is not None:                # None: only send it (into a chat that is already at work)
        request["wait"] = wait
    if session_id:
        request["session_id"] = session_id
    if voice is not None:
        request["voice"] = {"data_base64": base64.b64encode(voice).decode("ascii")}
    path = os.environ.get("MUSEGADGET_SOCKET") or "/tmp/musegadget/musegadget.sock"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout((wait or 30) + 30)
            sock.connect(path)
            sock.sendall(json.dumps(request).encode() + b"\n")
            reply = json.loads(sock.makefile("rb").readline())
    except (OSError, ValueError) as err:
        return False, f"連不上 Muse 服務({err})"
    if not reply.get("ok"):
        return False, str(reply.get("error") or "沒有送達")
    if wait is None:
        return True, ""
    text = reply.get("reply")
    if not isinstance(text, str) or not text.strip():
        return False, str(reply.get("detail") or "Muse 沒有文字回覆")
    return True, text.strip()


def muse_machine_state() -> str:
    return muse_machine().get("state", "")


def why_unreachable(reply: str) -> str:
    """A failed message's reason, in words the owner can act on."""
    if "not connected" not in reply and "連不上" not in reply:
        return f"沒有收到 Muse 的回覆:{reply}"
    state = muse_machine_state()
    if state.upper() in ("SUSPENDED", "STOPPED", "HIBERNATED", "PAUSED"):
        return ("Niki 的主機現在是休眠狀態,Brick 叫不醒她。請用手機開 Muse App 跟她說句話,"
                "她醒來後 Brick 一兩分鐘內會自己連上。")
    if state:
        return f"Brick 還沒連上 Niki(她的主機狀態:{state})。Brick 會自己重試,稍等一下再試。"
    return "Brick 連不上 Muse。請確認 Wi-Fi 有連上;Brick 會自己重試。"


def service_connected() -> tuple:
    """(connected, when): whether musegadget is registered with Muse just now, by its own log."""
    try:
        with open(BM / "log" / "musegadget.log", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 60000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None, ""
    for line in reversed(lines):
        if "registered with the Muse" in line:
            return True, line[11:16]
        if "session ended" in line or "session failed" in line or "VM fetch failed" in line or "not paired" in line:
            return False, line[11:16]
    return None, ""


def wifi_name() -> str:
    try:
        out = subprocess.run(["iw", "dev", "wlan0", "link"], capture_output=True, text=True, timeout=5).stdout
        return next((line.split("SSID:", 1)[1].strip() for line in out.splitlines() if "SSID:" in line), "")
    except (OSError, subprocess.SubprocessError):
        return ""


def link_summary() -> str:
    if not PAIRING_FILE.exists():
        return "還沒配對"
    connected, _ = service_connected()
    return "已連線" if connected else "沒有連上" if connected is False else "連線中"


def link_check() -> str:
    """Each step between the Brick and Niki, tried in turn; what is wrong, and what to do about it."""
    import socket as _socket
    lines, advice = [], ""

    def step(ok, text: str) -> None:
        lines.append(("○ " if ok else "× ") + text)

    paired = PAIRING_FILE.exists()
    step(paired, "已經和 Muse 配對" if paired else "還沒有和 Muse 配對")
    if not paired:
        return "\n".join(lines) + "\n請選「配對這台 Brick」。"
    name = wifi_name()
    step(bool(name), f"Wi-Fi:{name}" if name else "Wi-Fi 沒有連上")
    if not name:
        return "\n".join(lines) + "\n請先到 Brick 的系統設定連上 Wi-Fi。"
    try:
        _socket.getaddrinfo("api.muse.ai", 443)
        named = True
    except OSError:
        named = False
    step(named, "找得到 Muse 的伺服器" if named else "找不到 Muse 的伺服器(網路或 DNS 有問題)")
    if not named:
        return "\n".join(lines) + "\nWi-Fi 連著但上不了網,請檢查路由器或網路。"
    machine = muse_machine()
    step(bool(machine), "Muse 認得這台 Brick" if machine else "Muse 不回應或不認得這台 Brick")
    if not machine:
        return "\n".join(lines) + "\n稍後再試;一直這樣的話,請重新配對。"
    state = machine.get("state") or "?"
    awake = state.upper() in ("RUNNING", "LIVE", "READY", "UNKNOWN", "?")
    step(awake, f"Niki 的主機:{state}")
    if not awake:
        return "\n".join(lines) + "\nNiki 的主機在休眠,Brick 叫不醒她。請用手機開 Muse App 跟她說句話。"
    connected, when = service_connected()
    step(bool(connected), f"已經連上 Niki({when})" if connected else "還沒連上 Niki")
    advice = "一切正常。" if connected else "Brick 每分鐘會自己重試,稍等一下。"
    return "\n".join(lines) + "\n" + advice


class Pairing:
    """Pairing from the Brick's own screen: Bluetooth setup is opened (pair.sh, as
    from a terminal), the owner adds the device in the Muse app, and the Brick
    starts over as that Muse's. Until it succeeds the pairing in use is kept."""

    WINDOW_S = 600

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.state = {"phase": "idle"}      # idle | opening | waiting | paired | failed

    def start(self) -> None:
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return
            self.state = {"phase": "opening", "deadline": time.time() + self.WINDOW_S, "name": ""}
            try:
                self.process = subprocess.Popen(
                    ["/bin/sh", str(BM / "bin" / "pair.sh"), "--force", "--timeout", str(self.WINDOW_S)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                    env=dict(os.environ, PYTHONUNBUFFERED="1"))
            except OSError as err:
                self.state = {"phase": "failed", "error": str(err)[:120]}
                return
        threading.Thread(target=self._follow, args=(self.process,), daemon=True).start()
        screen.invalidate()

    @staticmethod
    def _put_away_unowned() -> None:
        """Data from before accounts were told apart, whose Muse could never be asked:
        it is not the new pairing's, so it goes out of sight (state/profiles/previous-...)."""
        if STATE != DEVICE_STATE:
            return
        names = [name for name in PERSONAL if (DEVICE_STATE / name).exists()]
        if not names:
            return
        away = DEVICE_STATE / "profiles" / time.strftime("previous-%Y%m%d-%H%M%S")
        try:
            away.mkdir(parents=True, exist_ok=True)
            for name in names:
                os.replace(DEVICE_STATE / name, away / name)
            log("put away data of an unknown earlier pairing:", away.name)
        except OSError as err:
            log("could not put the earlier pairing's data away:", err)

    def _follow(self, process) -> None:
        said = []
        for line in process.stdout:
            line = line.strip()
            if line:
                said.append(line)
            if "choose " in line:                   # "and choose <the Brick's Bluetooth name>."
                self.state.update(phase="waiting", name=line.split("choose ", 1)[1].rstrip(". "),
                                  deadline=time.time() + self.WINDOW_S)
                screen.invalidate()
        code = process.wait()
        log("pairing ended:", code, " | ".join(said[-3:])[:200])
        if self.state.get("phase") == "idle":       # cancelled
            return
        if code == 0:
            self._put_away_unowned()
            try:
                ACCOUNT_FILE.unlink()               # the earlier pairing's; never the new one's
            except OSError:
                pass
            remember_account()                      # (asked again at start if Muse cannot be asked now)
            self.state = {"phase": "paired"}
            screen.invalidate()
            time.sleep(4)
            restart_services()
        else:
            last = said[-1] if said else ""
            reason = ("沒有在時間內完成配對。" if "window closed" in last.lower()
                      else "SDK 金鑰有問題,請先在電腦上重新設定。" if "can't pair" in last.lower()
                      else "藍牙打不開。" if "bluetooth" in last.lower() else last[:80] or "配對沒有完成。")
            self.state = {"phase": "failed", "error": reason}
            screen.invalidate()

    def cancel(self) -> None:
        with self.lock:
            process, self.state = self.process, {"phase": "idle"}
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGINT)   # the setup window closes; pair.sh puts Bluetooth back
            except OSError:
                pass
        screen.invalidate()

    def view(self) -> dict:
        state = dict(self.state)
        if "deadline" in state:
            state["left"] = max(0, int(state.pop("deadline") - time.time()))
        return state


pairing = Pairing()

_reconnected_at = float("-inf")


def reconnect_now() -> None:
    """The owner has just opened the Muse screen and Muse is not connected: connect now,
    not when the SDK's wait (up to a minute) runs out. Only the connection is started
    again, and not twice in two minutes."""
    global _reconnected_at
    connected, _ = service_connected()
    if connected is not False or not PAIRING_FILE.exists() or time.monotonic() - _reconnected_at < 120:
        return
    _reconnected_at = time.monotonic()
    state = muse_machine_state()
    if state.upper() == "SUSPENDED":
        # Nothing here can wake it (the SDK's issue 701): say so, and what does.
        log("the Muse screen was opened while Muse's machine is suspended: telling the owner")
        notice("Niki 的主機在休眠,Brick 叫不醒她。請用手機開 Muse App 跟她說句話。")
        return
    log(f"the Muse screen was opened while Muse is not connected (machine: {state or '?'}): connecting again at once")
    try:
        subprocess.Popen(["/bin/sh", str(BM / "bin" / "service.sh"), "restart-link"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as err:
        log("could not start the connection again:", err)


def restart_services() -> None:
    """Start the Brick's Muse services over (the paired Muse changed: its data is another's)."""
    log("restarting the services: the pairing changed")
    try:
        subprocess.Popen(["/bin/sh", str(BM / "bin" / "service.sh"), "restart"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as err:
        log("could not restart the services:", err)


def unpair() -> None:
    """Forget the pairing. The Muse's data stays in its profile, out of sight, for when it is paired again."""
    for path in (PAIRING_FILE, ACCOUNT_FILE):
        try:
            path.unlink()
        except OSError:
            pass
    log("unpaired from the Brick's screen")
    time.sleep(3)                           # (the screen says so first)
    restart_services()


_page_here: dict = {"station": "", "name": "", "showing": "", "at": 0.0}


def page_here(station: str, name: str, showing: str) -> None:
    """Where the owner is in the room, as the page reports it: which piece of furniture
    NIKI is standing at, and what is on screen. The room is drawn in the browser now, so
    this is the only way the daemon knows -- and Muse is told, as it always was."""
    _page_here.update(station=station, name=name, showing=showing, at=time.time())


def office_status() -> dict:
    """What is on the Muse screen right now, for Muse (brick.status, and the note sent
    along with the owner's messages). Nothing, while nobody is looking at it."""
    if not ui_open() or not _page_here["at"]:
        return {}
    return {"office": {"niki": {"at": _page_here["station"] or None, "at_name": _page_here["name"]},
                       "showing": _page_here["showing"] or "room"}}


def office_note() -> str:
    """A line sent along with the owner's message, so Muse knows where it was said."""
    state = office_status().get("office", {})
    niki = state.get("niki")
    if not niki:
        return ""
    where = i18n.named(f"Niki 站在{niki['at_name']}前" if niki["at_name"] else "Niki 站在辦公室中間")
    return f"(Brick 辦公室:{where})"


_jobs = 0
_jobs_lock = threading.Lock()


def _job(change: int) -> None:
    """Count the requests Muse is working on; the screen shows it while any is."""
    global _jobs
    with _jobs_lock:
        _jobs = max(0, _jobs + change)
        screen.busy = "Niki 處理中…" if _jobs else ""
    screen.invalidate()


def say(text: str, shown: str | None = None, voice: bytes | None = None, wait: int = REPLY_WAIT_S) -> tuple:
    """Send the person's message to Muse and show the answer. `shown` is what
    the history records when the text itself is a long prepared prompt."""
    label = shown or text
    post("me", label)
    last_request.clear()
    last_request.update(label=label, started=time.time())
    _job(+1)
    ok, reply = False, ""
    try:
        note = office_note()
        ok, reply = muse_request(f"{text}\n{note}".strip() if note else text, voice, wait)
        last_request.update(finished=time.time(), ok=ok)
        _job(-1)
        if ok:
            post("muse", reply)
        else:
            post("system", why_unreachable(reply), title="系統")
    except Exception as err:
        last_request.update(finished=time.time(), ok=False)
        _job(-1)
        reply = str(err)
        post("system", f"送出失敗:{err}", title="系統")
    return ok, reply


QUICK_CHAT_FILE = STATE / "quick_chat"


def quick_say(prompt: str, label: str, voice: bytes | None = None) -> tuple:
    """Like say(), in the chat kept for quick errands."""
    import uuid
    try:
        chat = str(uuid.UUID(QUICK_CHAT_FILE.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        chat = str(uuid.uuid4())
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            QUICK_CHAT_FILE.write_text(chat, encoding="utf-8")
        except OSError:
            pass
    post("me", label)
    _job(+1)
    try:
        ok, reply = muse_request(prompt, voice, wait=60, session_id=chat)
    finally:
        _job(-1)
    post("muse", reply) if ok else post("system", why_unreachable(reply), title="系統")
    return ok, reply


MAIL_PROMPT = (
    "這段語音是我想寫的一封信:要寄給誰、大概要說什麼。請一步一步帶我完成,全程在我的 Brick 上進行:\n"
    "1. 收件人不確定(同名的人、找不到地址)或內容缺了關鍵資訊時,先用 brick.ask 問我,一次只問一件事,給我選項。\n"
    "2. 擬好後,用 brick.show 把完整草稿顯示給我:收件人、主旨、內文(純文字)。語氣照我平常寫信的樣子。\n"
    "3. 接著用 brick.ask 問我「這封信要怎麼處理?」,選項:存成草稿、請NIKI修改、不要了。\n"
    "   存成草稿:存進我信箱的草稿匣,再用一句話告訴我存好了。\n"
    "   請NIKI修改:回覆一句「請按住 Y 說要怎麼改」,等我下一段語音,改完再回到第 2 步。\n"
    "   不要了:什麼都不存。\n"
    "絕對不要自己把信寄出去,寄信由我自己到信箱按。如果你現在連不到我的信箱,照樣擬稿給我看,並告訴我沒辦法存草稿。")


TV_REMOTE_PROMPT = (
    "我正在 Brick 的電視上看「{title}」,這段語音是我邊看邊對你說的。如果我要換影片或看別的,"
    "用 brick.tv 指令(action 用 search,query 填搜尋關鍵字):候選會以選單疊在影片上讓我自己選,你不要替我選。"
    "只有我明確指定某一部、給了連結,或說「直接播」時,才用 action play。要關電視就 action 用 stop。"
    "其他的事照常處理。回覆請很短(一句話以內),它會直接疊在影片畫面上。")


def tv_voice(recorder: VoiceNote) -> None:
    """Hold Y while a video plays: the owner talks to Niki without leaving the TV."""
    data = recorder.stop()
    tv.send("listen off"); music.send("listen off")
    if len(data) < 16000 or getattr(recorder, "length", 0.0) < 0.5:
        return
    watching = (tv.now or {}).get("title", "")
    tv.send("text Niki 處理中…")
    ok, reply = say(TV_REMOTE_PROMPT.format(title=watching),
                    shown=f"(看電視時說的話 {recorder.length:.0f} 秒)", voice=data)
    # (say() has posted the reply, and a post made while a video is on is shown over it.)


MUSIC_PROMPT = (
    "這段語音是我想在 Brick 點唱機聽的音樂,越快越好,不用多想:聽出我要什麼,用 brick.jukebox 指令,query 填適合在 YouTube 搜尋的關鍵字。"
    "我指定了某一首歌就用 action song(直接播,後面接著播相關的);只說了歌手、曲風或心情就用 action songs(把清單列在 Brick 上讓我選)。"
    "只回覆一句話,例如「播放:歌名」或「找到了,請選一首」。")

TV_SEARCH_PROMPT = (
    "這段語音是我想在 Brick 的電視上找的 YouTube 影片。請聽出我要找什麼,用 brick.tv 指令"
    "(action 用 search,query 是適合搜尋的關鍵字)把結果列在我的 Brick 上,然後只回覆一句「找到了,請選一部。」"
    "不要自己開始播放。")


def send_voice_note(recorder: VoiceNote) -> None:
    data = recorder.stop()
    seconds = getattr(recorder, "length", 0.0)
    if len(data) < 16000 or seconds < 0.5:      # under half a second: a slip of the thumb
        return
    if screen.dictation == "tv":
        screen.dictation = False
        say(TV_SEARCH_PROMPT, shown=f"(找影片 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation == "find":
        screen.dictation = False
        say(FIND_PROMPT, shown=f"(找檔案 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation == "rework":
        screen.dictation = False
        project = project_name(getattr(screen, "voice_target", ""))
        if project:
            say(REWORK_PROMPT.format(project=project), shown=f"(修改「{project}」 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation == "redo":
        screen.dictation = False
        target = documents.get(getattr(screen, "voice_target", None))
        if target:
            post("me", f"(對「{target['title']}」說了要怎麼改 {seconds:.0f} 秒)")
            post("system", f"好,「{target['title']}」我照你說的重做,做完會通知你。", title="辦公桌")
            run_document(target["id"], voice=data)
    elif screen.dictation == "add":
        screen.dictation = False
        add_to_task(getattr(screen, "voice_target", None), data, seconds)
    elif screen.dictation == "calendar":
        screen.dictation = False
        ok, _ = say(CALENDAR_PROMPT, shown=f"(登記行事曆 {seconds:.0f} 秒)", voice=data)
        if ok:                              # the wall calendar follows what was just entered
            sync_calendar()
    elif screen.dictation == "goal":
        screen.dictation = False
        goal = getattr(screen, "voice_target", None)
        about = f",說的是「{goal['title']}」(ID {goal['id']})這一項" if isinstance(goal, dict) else ""
        say(GOAL_PROMPT.format(about=about), shown=f"(修改目標 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation == "music":
        screen.dictation = False
        quick_say(MUSIC_PROMPT, f"(點歌 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation == "mail":
        screen.dictation = False
        say(MAIL_PROMPT, shown=f"(寫信 {seconds:.0f} 秒)", voice=data)
    elif screen.dictation:
        screen.dictation = False
        say(DICTATION_PROMPT, shown=f"(口述文件 {seconds:.0f} 秒)", voice=data)
    else:
        say("", shown=f"(語音訊息 {seconds:.0f} 秒)", voice=data)


def office_menu(station: str, label: str, prompt: str, remove: bool) -> dict:
    """Add or remove one of Muse's own items on a piece of furniture's menu."""
    known = {s["id"]: s for s in office_view.load_office(BM / "office.json", Path("/nonexistent"))["stations"]}
    if station not in known:
        raise ValueError(f"station must be one of {', '.join(known)}")
    label = label.strip()
    if not label or len(label) > 14:
        raise ValueError("label is required, at most 14 characters")
    path = STATE / "office_menus.json"
    try:
        extras = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(extras, dict):
            extras = {}
    except (OSError, ValueError):
        extras = {}
    items = [i for i in extras.get(station, []) if isinstance(i, dict) and i.get("label") != label]
    if not remove:
        if not prompt.strip():
            raise ValueError("prompt is required: the sentence sent to Muse when the item is chosen")
        if len(known[station]["menu"]) + len(items) >= office_view.MAX_MENU_ITEMS:
            raise ValueError(f"that menu is full ({office_view.MAX_MENU_ITEMS} items); remove one first")
        items.append({"label": label, "prompt": prompt.strip()[:600]})
    extras[station] = items
    STATE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(extras, ensure_ascii=False, indent=1), encoding="utf-8")
    menus = {s["id"]: [i["label"] for i in s["menu"]]
             for s in office_view.load_office(BM / "office.json", path)["stations"]}
    return {"ok": True, "menus": menus, "note": "shown the next time the Muse screen is opened"}


# -- Buttons ------------------------------------------------------------------

def find_input() -> str | None:
    name = None
    for line in _read("/proc/bus/input/devices").splitlines():
        if line.startswith("N:"):
            name = line.split("=", 1)[1].strip('"')
        elif line.startswith("H:") and name == INPUT_NAME:
            for word in line.split():
                if word.startswith("event"):
                    return "/dev/input/" + word
    return None


def input_loop() -> None:
    size = struct.calcsize("llHHi")
    while True:
        path = find_input()
        if not path:
            time.sleep(5)
            continue
        try:
            with open(path, "rb", buffering=0) as device:
                while True:
                    data = device.read(size)
                    if len(data) < size:
                        break
                    _, _, kind, code, value = struct.unpack("llHHi", data)
                    if kind not in (EV_KEY, EV_ABS):
                        continue
                    # While the browser has the display the buttons are the page's. Both
                    # of us are handed every event, so without this a press would be acted
                    # on twice: B would close a screen that is not in front, Y would open
                    # the microphone behind the page's back.
                    if browser_has_screen() and not screen.foreground:
                        continue
                    screen.event(kind, code, value)
        except OSError as err:
            log("input device error:", err)
        time.sleep(2)


# -- HTTP ---------------------------------------------------------------------

class PageVoice:
    """A voice note the page starts and ends.

    The office's own recorder lives on `screen` and is driven by the screen's loop: Y
    holds it open, `voice_tick` watches the length, and the loop's buttons end it. While
    the browser has the display that loop is not running at all, so a note started from
    the page keeps its own recorder and its own watchdog for the length cap.

    Where it goes is the office's business, not a second answer: `screen.dictation` and
    `screen.voice_target` are set exactly as `listen_now` sets them, and `send_voice_note`
    reads them to decide whether this was a task, a calendar entry or just a message.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.recorder: VoiceNote | None = None
        self.started = 0.0              # wall clock, so the page can count the seconds
        self.cap: threading.Timer | None = None

    def state(self) -> dict:
        with self.lock:
            # The start, not the seconds: a number that climbs would make the event
            # stream see a change on every tick for as long as the recording lasts.
            return {"recording": self.recorder is not None, "started": self.started}

    def start(self, purpose: str = "", target=None) -> None:
        with self.lock:
            if self.recorder is not None:
                return                  # already listening: not an error, just the same state
            if call.active():
                raise ValueError("a call is going on")
            if screen.recorder is not None:
                raise ValueError("the screen is already recording")
            try:
                self.recorder = VoiceNote()
            except OSError as err:
                log("could not start recording:", err)
                raise ValueError("the microphone could not be opened") from err
            self.started = time.time()
            # No purpose at all is a message, nothing more: that is what holding the button
            # and talking has always been. A truthy `dictation` means a dictated errand, and
            # would have Muse open a folder and read the words back.
            screen.dictation = (purpose if purpose in VOICE_PURPOSES else bool(purpose))
            screen.voice_target = target
            self.cap = threading.Timer(VoiceNote.MAX_S, self.send)
            self.cap.daemon = True
            self.cap.start()

    def _take(self) -> VoiceNote | None:
        with self.lock:
            recorder, self.recorder, self.started = self.recorder, None, 0.0
            if self.cap is not None:
                self.cap.cancel()
                self.cap = None
        return recorder

    def send(self) -> None:
        recorder = self._take()
        if recorder is not None:
            threading.Thread(target=send_voice_note, args=(recorder,), daemon=True).start()

    def cancel(self) -> None:
        recorder = self._take()
        if recorder is not None:
            recorder.cancel()
            screen.dictation = False


VOICE_PURPOSES = ("tv", "mail", "find", "rework", "add", "redo", "music", "calendar", "goal")
page_voice = PageVoice()


_watchers = 0
_watchers_lock = threading.Lock()


def ui_open() -> bool:
    """Is the page in front? One is counted while its event stream is connected, which it
    keeps open for as long as it is on screen. The Brick's own screen and the page are the
    two ways the owner looks at Muse, and most things that ask "is anyone looking" mean
    either of them."""
    with _watchers_lock:
        return _watchers > 0


def _watching(by: int) -> None:
    global _watchers
    with _watchers_lock:
        _watchers = max(0, _watchers + by)


def looking() -> bool:
    """The owner has Muse in front of them, on the Brick's screen or in the browser."""
    return bool(screen.foreground) or ui_open()


def browser_pids() -> list:
    """The browser's processes, if it is running. Nothing here knows it by name: the
    launcher starts it as ./bin/wpe-tsp, which neither pgrep -x nor killall matches."""
    found = []
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:                         # no /proc: nothing of the sort is running
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            line = (entry / "cmdline").read_bytes().decode("utf-8", "replace")
        except OSError:
            continue
        if "bin/wpe-tsp" in line:
            found.append(int(entry.name))
    return found


_browser_seen: tuple = (0.0, False)


def browser_has_screen() -> bool:
    """Is the browser the thing on the display right now?

    Both it and this daemon read the same evdev device -- an event goes to every reader,
    so neither takes the buttons from the other, and without this both would act on them
    at once. Asked for on every button, so the answer is kept for a moment: walking
    /proc a few hundred times a second to decide whether to ignore a press would cost
    more than the press.
    """
    global _browser_seen
    when, running = _browser_seen
    now = time.monotonic()
    if now - when > 1.0:
        running = bool(browser_pids())
        _browser_seen = (now, running)
    return running


def leave_browser() -> None:
    """Ask the browser to quit, and wait for it to let go of the display.

    Its launcher runs it in a loop and breaks out on any exit but 75, so a polite TERM
    ends the app and MainUI comes back.
    """
    global _browser_seen
    gone = []
    for pid in browser_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            gone.append(pid)
        except OSError:
            pass
    _browser_seen = (0.0, False)            # ask again rather than trust the kept answer
    for _ in range(50):                     # up to five seconds for the display to be free
        if not any(Path(f"/proc/{pid}").exists() for pid in gone):
            break
        time.sleep(0.1)
    if gone:
        log("the browser was asked to let the screen go:", gone)


def last_message() -> dict | None:
    """The newest message. The page uses it to have NIKI say what has just come in where
    she stands, rather than only in the messages. It is cut long rather than short: the
    room turns it into pages, and anything past this is still whole in the messages."""
    if not inbox.messages:
        return None
    newest = inbox.messages[-1]
    # What it carries comes too: a document (brick.page) or a picture (brick.image) opens
    # by itself when it arrives, the way it did on the Brick's own screen. Saying only its
    # title and leaving it in the list would be the owner's cue to go looking for it.
    return {"role": newest.get("role", ""), "title": newest.get("title", ""),
            "time": newest.get("time", 0), "text": (newest.get("text") or "")[:2000],
            "document": newest.get("document", ""), "image": newest.get("image", "")}


_niki_told: dict = {"go": "", "emote": "", "at": 0.0}


def tell_niki(go: str, emote: str) -> None:
    """Muse walking NIKI somewhere, or giving her something to say over her head
    (brick.niki). The room in the browser takes it from the state and does the walking;
    only `at` changes when one arrives, so the stream stays quiet in between."""
    _niki_told.update(go=go, emote=emote, at=time.time())


_pictures: dict = {}            # (path, mtime) -> the JPEG the page is given


def ui_picture(path: str) -> bytes:
    """A picture one of the messages carries (brick.image), cut down to the screen.

    `brick.image` names a file anywhere on the Brick, so the page may only ask for one the
    inbox itself names: a path from the page is not a way to read the rest of the Brick.
    The Brick's screen is 1024x768 and Muse sends what it likes, so it is scaled here
    rather than handing the browser twelve megapixels to shrink on every frame.
    """
    with inbox.lock:
        known = any(message.get("image") == path for message in inbox.messages)
    if not known:
        raise LookupError(path)
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        raise LookupError(path)
    if (path, stamp) in _pictures:
        return _pictures[(path, stamp)]
    with Image.open(path) as opened:
        picture = ImageOps.exif_transpose(opened).convert("RGB")
    picture.thumbnail((1024, 768))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=88)
    _pictures.clear()               # one at a time: this is what is being looked at
    _pictures[(path, stamp)] = out.getvalue()
    return _pictures[(path, stamp)]


_room_plan: tuple = (0.0, None)


def room_plan() -> dict:
    """The room's own definition, kept for a few seconds. It comes from two files on disk,
    and the event stream wants it several times a second to say where the clones stand."""
    global _room_plan
    when, plan = _room_plan
    if plan is None or time.time() - when > 5.0:
        plan = office_view.load_office(BM / "office.json", STATE / "office_menus.json")
        _room_plan = (time.time(), plan)
    return plan


_clone_tiles: dict = {}         # a helper's key -> the tile she took, so she stays put


def clone_places() -> list:
    """Niki's other selves, and where each one is standing: a background task sits at its
    own desk, a helper stands beside the furniture she is working at. Each has a colour of
    her own, which is how the owner tells at a glance how much is going on at once.

    The office works this out as it seats them (`_seat_workers`); the page cannot see that,
    because the office is not running while the browser has the screen. So it is worked out
    here instead, from the same layout and by the same rule, and sent with the state."""
    plan = room_plan()
    desks = office_view.WORKER_DESKS
    taken = {tuple(t) for station in plan["stations"] for t in station["tiles"]}
    taken |= {tuple(d["tile"]) for d in plan.get("decor") or [] if d.get("kind") == "plant"}
    for slot, ((dx, dy), _seat) in enumerate(desks):
        if slot:                            # the first desk is the office's own, already a station
            taken |= {(dx, dy), (dx + 1, dy), (dx + 2, dy)}
    out = []
    for worker in hooks.workers():
        if worker["slot"] >= len(desks):
            continue
        seat = desks[worker["slot"]][1]
        taken.add(seat)
        out.append({"look": str(worker["slot"]), "tile": list(seat), "facing": "down",
                    "key": worker["id"],
                    "label": office_view.stage_label(worker["stage"]), "asking": worker["asking"],
                    **held_question(worker["id"])})
    helpers = hooks.helpers()
    for key in [k for k in _clone_tiles if k not in {h["key"] for h in helpers}]:
        del _clone_tiles[key]               # she finished and went
    for helper in helpers:
        home = next((s["tiles"][0] for s in plan["stations"] if s["kind"] == helper["kind"]), None)
        if home is None:
            continue
        tile = _clone_tiles.get(helper["key"])
        if tile is None or tuple(tile) in taken:
            found = office_view.free_tile_by(plan, helper["kind"], taken)
            if found is None:
                continue                    # nowhere to stand: she works unseen
            tile = list(found)
            _clone_tiles[helper["key"]] = tile
        taken.add(tuple(tile))
        # She works facing the furniture, the way she does on the Brick's own screen.
        facing = ("left" if tile[0] > home[0] else "right" if tile[0] < home[0]
                  else "up" if tile[1] > home[1] else "down")
        out.append({"look": helper["kind"], "tile": list(tile), "facing": facing,
                    "key": helper["key"],
                    "label": office_view.stage_label(helper["stage"]), "asking": helper["asking"],
                    **held_question(helper["key"])})
    return out


def held_question(key) -> dict:
    """The question this one of her is holding, if any. A background task's question waits
    with the task rather than cutting into whatever is on the screen: the owner walks over
    to her and answers it there, which is what it has always done in the office."""
    with _workers_lock:
        worker = _workers.get(key)
        ask = worker.get("ask") if worker else None
    if not ask:
        return {}
    return {"question": ask["question"], "options": list(ask["options"])}


def ui_state() -> dict:
    """Everything the page redraws itself from, in one small answer: it is asked for
    several times a second by the event stream, so nothing slow belongs here."""
    ask = hooks.current_ask()
    # `call_seconds` counts from `call.started`, which is 0 when no call has been made: it
    # only means anything while one is running. Asking for it anyway would put the wall
    # clock in here, and the stream below would then see a change every tick, forever.
    calling = hooks.call_state()
    return {"battery": hooks.battery(),
            "unread": hooks.unread(),
            "paired": hooks.paired(),
            "link": hooks.link_summary(),
            # The loudness goes with it, so the big NIKI's mouth can follow her voice the way
            # it does on the Brick's own screen. Only while a call is running: it would
            # otherwise be one more thing changing every tick for nothing to show for it.
            "call": {"state": calling,
                     "seconds": round(hooks.call_seconds(), 1) if calling != "idle" else 0.0,
                     "levels": [round(v, 3) for v in hooks.call_levels()] if calling != "idle" else [0.0, 0.0]},
            "busy": hooks.busy_text(),
            "progress": hooks.progress_text(),
            "listening": hooks.listening_for(),
            "voice": page_voice.state(),
            # The newest message, so the room can have NIKI say it where she stands. It
            # only changes when one arrives, so the stream stays quiet in between.
            "message": last_message(),
            "organizing": hooks.organizing(),
            # the waiting question carries a threading.Event, which is not for the page
            "ask": {"question": ask["question"], "options": list(ask["options"])} if ask else None,
            # Her other selves, each where she stands: the room draws them in their colours.
            "clones": clone_places(),
            "niki": dict(_niki_told),       # where Muse has asked her to go (brick.niki)
            "cabinet": {"found": cabinet.found_at, "results": len(cabinet.found)},
            "jukebox": hooks.jukebox_state(),
            "music": {**hooks.music_state(), "found": music.found_at, "results": len(music.results)},
            # `found` is when a search last landed: the page watches it and puts the list
            # up, the way the office opens its menu when Muse has looked something up.
            "tv": {"loading": hooks.tv_loading(), "background": hooks.tv_background(),
                   "found": tv.found_at, "results": len(tv.results)},
            "workers": hooks.workers()}


_sprites: dict[str, bytes] = {}
_sprite_boxes: dict[str, list] = {}


def sprite_box(name: str) -> list:
    """What a piece of the art actually covers, in pixels of its own image: left, top,
    right, bottom. The room walks around the drawing itself this way, rather than around
    whole tiles -- a plant does not fill its tile, and a desk is not as tall as one."""
    if name not in _sprite_boxes:
        ui_sprite(name)
    return _sprite_boxes[name]


def ui_sprite(name: str) -> bytes:
    """One piece of the room's art, as a PNG.

    The art is the room's own: office.py draws the furniture and Niki on a 16x16 grid of art
    pixels per tile, and has for as long as there has been a room. Rather than draw it a
    second time in the page, the page asks for it and puts it on a canvas. So the room in the
    browser is the same room, pixel for pixel, and there is one drawing of it to keep.
    """
    if name in _sprites:
        return _sprites[name]
    parts = name.split("-")
    tile = office_view.TILE
    if parts[0] == "niki" and len(parts) == 4:
        facing, frame, talking = parts[1], parts[2], parts[3] == "1"
        if facing not in ("up", "down", "left", "right") or frame not in ("0", "1"):
            raise LookupError(name)
        image = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
        office_view.draw_niki(ImageDraw.Draw(image), 0, 0, facing, int(frame), talking)
    elif parts[0] == "clone" and len(parts) == 4:
        # One of her other selves: the same drawing in another set of colours. The look is a
        # desk number (0-3) for a background task, or the furniture a helper works at.
        look, facing, frame = parts[1], parts[2], parts[3]
        colours = office_view.CLONE_LOOKS.get(int(look) if look.isdigit() else look)
        if (colours is None or facing not in ("up", "down", "left", "right")
                or frame not in ("0", "1")):
            raise LookupError(name)
        image = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
        office_view.draw_niki(ImageDraw.Draw(image), 0, 0, facing, int(frame), False, colours)
    elif parts[0] == "face" and len(parts) == 5:
        # NIKI from the shoulders up, the same drawing that comes forward during a call and
        # while she listens. It is drawn into the stage it was made for and then cut out.
        call, mouth, eyes, lift = parts[1], parts[2], parts[3], parts[4]
        if (call not in ("idle", "listening", "expecting", "connecting", "speaking")
                or not mouth.isdigit() or eyes not in ("open", "wide", "happy", "closed")
                or lift not in ("0", "1")):
            raise LookupError(name)
        unit, stage = office_view.PORTRAIT_U, Image.new("RGBA", (office_view.W, office_view.H), (0, 0, 0, 0))
        office_view.draw_portrait(ImageDraw.Draw(stage), int(mouth), eyes, int(lift), call)
        left, top = (office_view.W - 24 * unit) // 2, 44 - 6     # the portrait's own corner, head lifted
        image = stage.crop((left, top, left + 24 * unit, top + 30 * unit))
    elif parts[0] == "f" and len(parts) == 3 and parts[2].isdigit():
        drawer, wide = office_view.FURNITURE.get(parts[1]), int(parts[2])
        if drawer is None or not 1 <= wide <= 4:
            raise LookupError(name)
        image = Image.new("RGBA", (tile * wide, tile), (0, 0, 0, 0))
        drawer(ImageDraw.Draw(image), 0, 0, wide)
    else:
        raise LookupError(name)
    out = io.BytesIO()
    image.save(out, "PNG")
    _sprites[name] = out.getvalue()
    _sprite_boxes[name] = list(image.getbbox() or (0, 0, image.width, image.height))
    return _sprites[name]


def ui_api(method: str, name: str, body: dict) -> dict:
    """The data behind the page (/app/api/…). GET reads, POST acts.

    This is the same ground the office covers through `hooks`, offered over HTTP so the
    screen can be a page in the browser instead of Pillow on /dev/fb0. Nothing here
    draws anything: the page does its own drawing -- `game` keeps 2048's board, it does
    not play it. The hooks that exist only for the old room (`desks`, `helpers`,
    `open_output`) are deliberately absent.
    """
    get = method == "GET"
    name = name.strip("/")

    if name == "state":
        return ui_state()
    if name == "messages":
        limit = max(1, min(int(body.get("limit") or 50), MAX_MESSAGES))
        return {"messages": inbox.messages[-limit:], "unread": inbox.unread}
    if name == "language":
        # The page says the same things in the same words as the rest of the Brick, so it
        # is given i18n's own table rather than a second set of translations to keep.
        code = str(body.get("code") or settings.language)
        try:
            words = json.loads((i18n.LANG_DIR / f"{code}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            words = {}                      # the source language has no table, and needs none
        # The texts here call the Muse by a stand-in name, as the rest of the Brick's do; the
        # page puts the owner's own Muse into them the way i18n.named() does.
        return {"language": code, "source": i18n.SOURCE, "words": words,
                "muse": i18n.muse_name, "stand_in": i18n.STAND_IN}

    if name == "office":
        # The room itself: where everything stands, and what each thing offers. The same
        # definition the office has always used, Muse's own menu items merged in.
        room = room_plan()
        # What each thing covers, so the page can walk around the drawing and not the tile.
        for station in room["stations"]:
            station["box"] = sprite_box(f"f-{station['kind']}-{len(station['tiles'])}")
        for thing in room.get("decor") or []:
            thing["box"] = sprite_box(f"f-{thing['kind']}-1")
        return {**room,
                "niki_box": sprite_box("niki-down-0-0"),
                "cols": office_view.COLS, "rows": office_view.ROWS, "tile": office_view.TILE,
                "floor": [office_view.FLOOR_A, office_view.FLOOR_B],
                "wall": office_view.WALL, "wall_trim": office_view.WALL_TRIM,
                # The work desks: furniture like any other, and always there, whether a task
                # is being done at one or it stands empty. The first is the office's own desk
                # (a station already), so only the others are drawn from this.
                "desks": [{"tile": list(desk), "seat": list(seat), "slot": slot,
                           "box": sprite_box("f-desk-3")}
                          for slot, (desk, seat) in enumerate(office_view.WORKER_DESKS)],
                "workers": hooks.workers()}

    if name == "cabinet":
        if get:
            # `found` is the few Muse picked out (brick.cabinet show), not the whole
            # catalogue: the page opens those on their own when the stamp moves.
            return {"items": hooks.cabinet_items(), "synced": hooks.cabinet_synced(),
                    "found": list(cabinet.found), "found_at": cabinet.found_at}
        if body.get("action") == "sync":
            hooks.cabinet_sync()
            return {"ok": True}
        if body.get("action") == "text":    # a .md note's whole text, already on the Brick
            item = body.get("item")
            if not isinstance(item, dict):
                raise ValueError("item is required: the cabinet entry, with its key and group")
            return {"text": hooks.cabinet_text(item)}
        raise ValueError("action must be sync or text")

    if name == "tasks":
        if get:
            return {"tasks": hooks.documents()}
        action, doc_id = str(body.get("action") or ""), body.get("id")
        if action == "file":
            ids = body.get("ids")
            if not isinstance(ids, list):
                raise ValueError("ids must be a list of task ids")
            hooks.file_documents(ids)
            return {"ok": True}
        if doc_id is None:
            raise ValueError("id is required")
        if action == "run":
            hooks.run_document(doc_id)
        elif action == "redo":
            hooks.redo_document(doc_id)
        elif action == "delete":
            hooks.delete_document(doc_id)
        else:
            raise ValueError("action must be run, redo, delete or file")
        return {"ok": True}

    if name in ("calendar", "board"):
        items = hooks.calendar_events if name == "calendar" else hooks.board_items
        synced = hooks.calendar_synced if name == "calendar" else hooks.board_synced
        sync = hooks.calendar_sync if name == "calendar" else hooks.board_sync
        if get:
            return {"items": items(), "synced": synced()}
        if body.get("action") != "sync":
            raise ValueError("action must be sync")
        sync()
        return {"ok": True}

    if name == "media":
        if get:
            tv_query, tv_found = hooks.tv_results()
            music_query, music_found, music_queue = hooks.music_songs()
            return {"tv": {"query": tv_query, "results": tv_found, "history": hooks.tv_history(),
                           "loading": hooks.tv_loading(), "background": hooks.tv_background()},
                    "jukebox": {"channels": hooks.jukebox_channels(), **hooks.jukebox_state()},
                    "music": {"query": music_query, "results": music_found,
                              "queue": music_queue, **hooks.music_state()}}
        action = str(body.get("action") or "")
        if action == "tv_play":
            video = body.get("video")
            if not isinstance(video, dict):
                raise ValueError("video is required")
            start = float(body.get("start") or 0.0)
            if body.get("here"):            # the picture too: the display goes back to the Brick
                hooks.tv_watch_here(video, start)
            else:                           # sound only: the browser is holding the display
                hooks.tv_play(video, start, bool(body.get("background")))
        elif action == "tv_search":
            hooks.arm_tv_search()
        elif action == "jukebox_play":
            channel = body.get("channel")
            if not isinstance(channel, dict):
                raise ValueError("channel is required")
            hooks.jukebox_play(channel)
        elif action == "jukebox_stop":
            hooks.jukebox_stop()
        elif action == "volume":
            return {"volume": hooks.jukebox_volume(int(body.get("volume", 0)))}
        elif action == "music_play":
            hooks.music_play(int(body.get("index") or 0), body.get("songs"))
        elif action == "music_pause":
            hooks.music_pause()
        elif action == "music_step":
            hooks.music_step(int(body.get("by") or 1))
        else:
            raise ValueError("action must be one of tv_play, tv_search, jukebox_play, "
                             "jukebox_stop, volume, music_play, music_pause, music_step")
        return {"ok": True}

    if name == "say":
        if get:
            raise LookupError(name)
        action = str(body.get("action") or "")
        if action == "ask":                 # a question for Muse, answered on the screen
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                raise ValueError("prompt is required")
            hooks.ask_muse(prompt, str(body.get("label") or "")[:60])
        elif action == "quick":             # a small errand, answered in seconds
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                raise ValueError("prompt is required")
            hooks.quick_muse(prompt, str(body.get("label") or "")[:60])
        elif action == "answer":            # the waiting brick.ask
            key = body.get("worker")
            if key is not None:             # one a background task is holding, answered at her desk
                return {"ok": hooks.answer_worker(key, body.get("index"))}
            hooks.answer_ask(body.get("index"))
        # Speaking is how the owner answers: the Brick's keyboard comes from the
        # browser's XKB layouts, which have letters and no way to write Chinese. The
        # page starts the recording, says how long it has been going, and ends it.
        elif action == "listen":
            page_voice.start(str(body.get("purpose") or ""), body.get("target"))
            return {"ok": True, **page_voice.state()}
        elif action == "send":
            page_voice.send()
            return {"ok": True, **page_voice.state()}
        elif action == "cancel":
            page_voice.cancel()
            return {"ok": True, **page_voice.state()}
        # Y twice in the room, the way it has always been in the office: a call starts, and
        # the same two taps end it. One button for both, so there is nothing to learn.
        elif action == "call":
            if call.active():
                threading.Thread(target=call.stop, daemon=True).start()
            elif page_voice.state()["recording"] or screen.recorder is not None:
                raise ValueError("a voice note is being recorded")
            else:
                threading.Thread(target=call.start, daemon=True).start()
            return {"ok": True, "state": call.state()}
        elif action == "dictate":
            hooks.arm_dictation()
        elif action == "organize":
            hooks.organize()
        elif action == "tidy_mail":
            hooks.tidy_mail()
        else:
            raise ValueError("action must be one of ask, quick, answer, listen, send, "
                             "cancel, call, dictate, organize, tidy_mail")
        return {"ok": True}

    if name == "settings":
        if get:
            return {**hooks.settings(), "pairing": hooks.pairing_view(), "paired": hooks.paired()}
        action = str(body.get("action") or "")
        if action == "language":
            code = str(body.get("code") or "")
            if code not in LANGUAGES:
                raise ValueError(f"code must be one of {', '.join(LANGUAGES)}")
            hooks.set_language(code)
        elif action == "autostart":
            hooks.set_autostart(body.get("on") is True)
        elif action == "pair":
            hooks.pairing_start()
        elif action == "pair_cancel":
            hooks.pairing_cancel()
        elif action == "unpair":
            hooks.unpair()
        elif action == "link_check":
            hooks.link_check()
        else:
            raise ValueError("action must be one of language, autostart, pair, pair_cancel, "
                             "unpair, link_check")
        return {"ok": True}

    if name == "browse":                    # leaves the page: the browser is already here
        if get:
            raise LookupError(name)
        url = str(body.get("url") or "").strip()
        if not url:
            raise ValueError("url is required")
        return {"ok": hooks.browse(url)}

    if name == "size":
        # What the page was actually given. Said once, when it starts.
        if get:
            raise LookupError(name)
        log(f"page: {int(body.get('width') or 0)}x{int(body.get('height') or 0)} CSS pixels, "
            f"ratio {body.get('ratio')}")
        return {"ok": True}

    if name == "here":
        # Where the owner is in the room, and what the page is showing. Muse is told this
        # with the owner's messages ("Niki is standing by the TV"), which it has always
        # been; since the room moved into the browser, the page is the only one who knows.
        if get:
            return dict(_page_here)
        page_here(str(body.get("station") or "")[:40], str(body.get("name") or "")[:40],
                  str(body.get("showing") or "")[:60])
        return {"ok": True}

    if name == "keys":
        # A bench, not a feature: the page reports every key it is handed, so the buttons a
        # browser actually delivers can be read off the Brick over ssh rather than guessed.
        # What this records is what the browser's app mode has to get right.
        if get:
            with _keys_lock:
                return {"keys": list(_keys_seen)}
        if body.get("clear"):
            with _keys_lock:
                _keys_seen.clear()
            return {"ok": True, "seen": 0}
        key, code = str(body.get("key") or "")[:40], str(body.get("code") or "")[:40]
        if not key:
            raise ValueError("key is required")
        with _keys_lock:
            # `kind` says what the browser turned the button into: a key, or a pointer.
            # A button that arrives as a pointer is one the app mode has to hand over whole.
            _keys_seen.append({"kind": str(body.get("kind") or "key")[:16], "key": key,
                               "code": code, "at": round(time.time(), 2)})
            del _keys_seen[:-KEYS_KEPT]
        return {"ok": True, "seen": len(_keys_seen)}

    if name == "document":
        # The words of a document Muse sent (brick.page). Only from where such documents are
        # kept: a path from the page is not a way to read the rest of the Brick.
        path = Path(str(body.get("path") or ""))
        try:
            path = path.resolve()
            path.relative_to(PAGES.resolve())
        except (OSError, ValueError):
            raise ValueError("path must be a document the Brick is keeping")
        try:
            return {"text": path.read_text(encoding="utf-8", errors="replace")[:MAX_PAGE_CHARS]}
        except OSError:
            raise LookupError(name)        # it has been rotated away

    if name == "mail":
        return {"report": hooks.mail_report(), "tidying": hooks.organizing("mail")}

    if name == "game":
        # 2048, which the page plays itself: the rules and the drawing are the browser's
        # (web/game2048.js), and the Brick only keeps the board between sittings. The same
        # file the arcade machine has always saved to, so a game left half-played on the old
        # screen is still there.
        if get:
            return hooks.game_load()
        saved = body.get("saved")
        if not isinstance(saved, dict):
            raise ValueError("saved must be the game as an object")
        board = saved.get("board")
        if not (isinstance(board, list) and len(board) == 4
                and all(isinstance(row, list) and len(row) == 4
                        and all(isinstance(v, int) and 0 <= v <= 1 << 20 for v in row)
                        for row in board)):
            raise ValueError("board must be four rows of four whole numbers")
        hooks.game_save({"board": [list(r) for r in board],
                         "score": max(0, int(saved.get("score") or 0)),
                         "best": max(0, int(saved.get("best") or 0)),
                         "kept_going": bool(saved.get("kept_going"))})
        return {"ok": True}

    raise LookupError(name)


def handle(method: str, path: str, body: dict) -> dict:
    if (method, path) == ("GET", "/status"):
        temp = _read("/sys/class/thermal/thermal_zone0/temp", "0")
        return {"battery": battery(), "cpu_temp_c": round(int(temp or 0) / 1000, 1),
                "muse_screen_open": screen.foreground, "voice_call": call.state(),
                "unread_messages": inbox.unread,
                "background_tasks": [{"id": i, "title": w["title"], "stage": w["stage"]}
                                     for i, w in list(_workers.items())],
                "jukebox": jukebox.state(),
                "tv": tv.state(),
                **office_status(),
                "messages": len(inbox.messages), "uptime_s": int(float(_read("/proc/uptime", "0 0").split()[0]))}
    if (method, path) == ("GET", "/doc/list"):
        return {"documents": [{**{k: d.get(k) for k in ("id", "title", "category", "body", "status", "result",
                                                        "outputs", "folder")}, "filed": bool(d.get("filed"))}
                              for d in documents.list()]}
    if path.startswith("/app/api/"):        # the page's own data: GET reads, POST acts
        return ui_api(method, path[len("/app/api/"):], body)
    if method != "POST":
        raise LookupError(path)
    if path == "/show":
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("text is required")
        return post("muse", text[:4000], body.get("notify", True) is not False,
                    title=str(body.get("title") or "")[:60])
    if path == "/image":
        image_path = str(body.get("path") or "")
        if not os.path.isfile(image_path):
            raise ValueError(f"no such file: {image_path}")
        with Image.open(image_path) as picture:
            picture.verify()
        return post("muse", str(body.get("caption") or "")[:1000], body.get("notify", True) is not False,
                    image=image_path)
    if path == "/page":
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("text is required: the document itself, as Markdown or plain text")
        if len(text) > MAX_PAGE_CHARS:
            raise ValueError(f"text is over {MAX_PAGE_CHARS} characters: send the part that matters most")
        title = " ".join(str(body.get("title") or "").split())[:60]
        return post("muse", title, body.get("notify", True) is not False, document=keep_page(text, title))
    if path == "/ask":
        question = str(body.get("question") or "").strip()
        options = body.get("options")
        if not question or not isinstance(options, list) or not 2 <= len(options) <= 6:
            raise ValueError("question and 2 to 6 options are required")
        timeout_s = max(5, min(float(body.get("timeout_s") or 120), 280))
        return screen.ask(question[:300], [str(o)[:80] for o in options], timeout_s)
    if path == "/led":
        led(**{k: body[k] for k in ("color", "effect", "cycles", "duration_ms", "zone") if k in body})
        return {"ok": True}
    if path == "/rumble":
        rumble(body.get("ms", 200))
        return {"ok": True}
    if path == "/screenshot":
        return {"path": screenshot(), "format": "png"}
    if path == "/clear":
        clear()
        return {"ok": True}
    if path == "/doc/add":
        title, project = " ".join(str(body.get("title") or "").split()), str(body.get("project") or "").strip()
        if title and not project and body.get("new") is not True:
            def alike(a: str, b: str) -> bool:
                a, b = a.replace(" ", ""), b.replace(" ", "")
                return len(a) >= 2 and len(b) >= 2 and (a in b or b in a)
            drawer = next((g for g in {i["group"] for i in cabinet.list()} - {"空間", "Google 文件", "未分類"}
                           if alike(g, title)), None)
            task = next((d for d in documents.list() if not d.get("filed") and alike(d["title"], title)), None)
            if drawer or task:
                what = (f"a project called {drawer} is in the cabinet" if drawer
                        else f"task {task['id']} ({task['title']}) is on the desk")
                raise ValueError(f"this looks like the same subject: {what}. To change that project, send this again "
                                 f"with project set to its folder name; only if the owner clearly wants a separate "
                                 f"new one, send it again with new set to true. If unsure, ask the owner with brick.ask.")
        document = documents.add(str(body.get("title") or ""), str(body.get("body") or ""), str(body.get("project") or ""))
        if body.get("start") is not False:
            # A new folder is handed to Muse at once (as its own request, after this one).
            threading.Thread(target=run_document, args=(document["id"],), daemon=True).start()
        return {"ok": True, "id": document["id"], "title": document["title"], "folder": document["folder"],
                "note": "the Brick now sends you this task as a separate message; do it then, not in this turn"}
    if path == "/cabinet":
        return cabinet_command(body)
    if path == "/board":
        return board_command(body)
    if path == "/calendar":
        return calendar_command(body)
    if path == "/doc/delete":           # for the owner's tools; Muse has no command for it
        documents.delete(body.get("id"))
        return {"ok": True}
    if path == "/doc/update":
        if not isinstance(body.get("id"), int) or isinstance(body.get("id"), bool):
            raise ValueError("id is required: the document's number")
        if all(body.get(key) is None for key in ("status", "result", "outputs", "filed", "project", "title")):
            raise ValueError("give status, result, outputs, project, title or filed")
        if body.get("filed") is not None and not isinstance(body["filed"], bool):
            raise ValueError("filed must be true or false")
        document = documents.update(body["id"], body.get("status"), body.get("result"), body.get("outputs"),
                                    body.get("filed"), body.get("project"), body.get("title"))
        with _workers_lock:                 # the one at its desk is doing what the title says now
            if body["id"] in _workers:
                _workers[body["id"]]["title"] = document["title"]
        screen.invalidate()
        if document["status"] in ("done", "failed") and body.get("status"):
            word = "完成了" if document["status"] == "done" else "沒有完成"
            post("system", f"「{document['title']}」{word}。到辦公桌的電腦可以看結果,看完可以歸檔。", title="檔案櫃")
        return {"ok": True, "id": document["id"], "status": document["status"]}
    if path == "/tv":
        return tv_command(body)
    if path == "/jukebox":
        return jukebox_command(body)
    if path == "/niki":
        places = [st["id"] for st in office_view.load_office(BM / "office.json", Path("/nonexistent"))["stations"]]
        go, emote = body.get("go"), str(body.get("emote") or "").strip()
        if go is not None and go not in places:
            raise ValueError(f"go must be one of {', '.join(places)}")
        if go is None and not emote:
            raise ValueError("give go (a place), emote (one or two characters), or both")
        if len(emote) > 2:
            raise ValueError("emote is at most two characters")
        tell_niki(go or "", emote)          # the room in the browser does the walking
        seen = looking()
        return {"ok": True, "seen": seen,
                **({} if seen else {"note": "the Muse screen is closed, so nobody saw it"})}
    if path == "/office/menu":
        return office_menu(str(body.get("station") or ""), str(body.get("label") or ""),
                           str(body.get("prompt") or ""), body.get("remove") is True)
    if path == "/call/start":
        result = call.start()
        if result.get("started") and not screen.foreground:
            notify()
        return result
    if path == "/call/stop":
        return call.stop()
    if path == "/ui/run":
        screen.run()
        return {"ok": True}
    if path == "/ui/close":
        screen.closed.set()
        return {"ok": True}
    raise LookupError(path)


class Handler(BaseHTTPRequestHandler):
    def _ui_file(self, rel: str) -> None:
        """One file of the page itself. Only what really lives under web/, and only the
        kinds of file a page is made of: this listens on 127.0.0.1, but a path is still
        not a way to read the rest of the Brick."""
        try:
            root = UI_DIR.resolve()
            target = (root / (rel or "index.html")).resolve()
            target.relative_to(root)                    # no climbing out with ..
            if target.is_dir():
                target = target / "index.html"
            kind = UI_TYPES.get(target.suffix.lower())
            data = target.read_bytes() if kind else None
        except (OSError, ValueError):
            data = kind = None
        if data is None:
            self.send_error(404, "no such file")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8" if kind.startswith("text/")
                             or kind.endswith(("javascript", "json", "svg+xml")) else kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")   # the page is edited and reloaded
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    def _ui_png(self, name: str) -> None:
        """A piece of the room's art (ui_sprite). Drawn once and kept, so the page may ask
        for it as plainly as for a file."""
        try:
            data = ui_sprite(name[:-4] if name.endswith(".png") else name)
        except LookupError:
            self.send_error(404, "no such sprite")
            return
        except Exception as err:
            log("could not draw", name, repr(err))
            self.send_error(500, "could not draw it")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")   # it never changes
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    def _ui_events(self) -> None:
        """The page's event stream. Rather than have every producer learn to publish, this
        watches `ui_state()` and sends it whenever it differs — the same trick the office
        uses to decide it must redraw, and it costs one thread for the one page."""
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            _watching(+1)               # one page in front, for as long as it listens
            last, beat = None, 0.0
            while True:
                data = json.dumps(ui_state(), ensure_ascii=False)
                now = time.time()
                if data != last:
                    self.wfile.write(f"event: state\ndata: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last, beat = data, now
                elif now - beat >= UI_HEARTBEAT_S:
                    self.wfile.write(b": still here\n\n")   # so a quiet stream is not taken for a dead one
                    self.wfile.flush()
                    beat = now
                time.sleep(1.0 / UI_EVENT_HZ)
        except OSError:                     # the page went away
            pass
        except Exception as err:
            log("event stream failed:", repr(err))
        finally:
            _watching(-1)

    def _ui_image(self, path: str) -> None:
        """A picture a message carries, fitted to the screen (ui_picture)."""
        try:
            data = ui_picture(path)
        except LookupError:
            self.send_error(404, "no such picture")
            return
        except Exception as err:
            log("could not open the picture", path, repr(err))
            self.send_error(500, "could not open it")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")   # the file may be written again
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    def _serve(self) -> None:
        path, _, query = self.path.partition("?")
        if path == "/app" or path.startswith("/app/"):
            rest = path[len("/app"):].lstrip("/")
            if rest == "api/events" and self.command == "GET":
                self._ui_events()
                return
            if rest.startswith("sprite/") and self.command == "GET":
                self._ui_png(rest[len("sprite/"):])
                return
            if rest == "picture" and self.command == "GET":
                want = urllib.parse.parse_qs(query).get("path", [""])[-1]
                self._ui_image(want)
                return
            if not rest.startswith("api/"):
                self._ui_file(rest)
                return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            if not isinstance(body, dict):
                raise ValueError("the body must be a JSON object")
            if query:       # a GET asks with its query string, a POST with its body
                body = {**{k: v[-1] for k, v in urllib.parse.parse_qs(query).items()}, **body}
            status, result = 200, handle(self.command, path, body)
        except LookupError:
            status, result = 404, {"error": "no such endpoint"}
        except (ValueError, TypeError) as err:
            status, result = 400, {"error": str(err)}
        except Exception as err:
            log("request failed:", self.path, repr(err))
            status, result = 500, {"error": repr(err)}
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    do_GET = do_POST = _serve

    def log_message(self, *args) -> None:
        pass


def main() -> int:
    threading.Thread(target=input_loop, daemon=True).start()
    threading.Thread(target=keep_working_flag, daemon=True).start()
    threading.Thread(target=stage_words.run, daemon=True).start()
    threading.Thread(target=muse_name.run, daemon=True).start()
    def leave(signum, frame) -> None:           # stopped by service.sh: take the music along
        for process in (tv.process, tv.resolver, call.warm):
            if process is not None:
                process.kill()
        with jukebox.lock:
            jukebox._halt()
        os._exit(0)

    signal.signal(signal.SIGTERM, leave)
    threading.Thread(target=jukebox.refresh_channels, daemon=True).start()
    threading.Thread(target=jukebox.resume, daemon=True).start()
    threading.Thread(target=jukebox.watch, daemon=True).start()
    threading.Thread(target=music.watch, daemon=True).start()
    threading.Thread(target=call.watch_warm, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    log(f"listening on 127.0.0.1:{PORT}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
