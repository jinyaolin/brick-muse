#!/mnt/UDISK/brick-muse/python/bin/python3
"""The `brick.*` Muse commands: each one is a call to brickd's local API.

musegadget runs `brick_cmd.py <command>` with the command's parameters as one
JSON object on stdin, and returns the JSON object printed here to Muse.
"""
import json
import sys
import urllib.error
import urllib.request

API = "http://127.0.0.1:8377"
# command -> (method, path, seconds to wait for brickd)
ROUTES = {
    "status": ("GET", "/status", 10),
    "show": ("POST", "/show", 10),
    "image": ("POST", "/image", 15),
    "page": ("POST", "/page", 15),
    "ask": ("POST", "/ask", 300),
    "led": ("POST", "/led", 10),
    "rumble": ("POST", "/rumble", 10),
    "screenshot": ("POST", "/screenshot", 20),
    "clear": ("POST", "/clear", 10),
    "call": ("POST", "/call/start", 10),
    "hang_up": ("POST", "/call/stop", 15),
    "office_menu": ("POST", "/office/menu", 10),
    "niki": ("POST", "/niki", 10),
    "jukebox": ("POST", "/jukebox", 25),
    "board": ("POST", "/board", 10),
    "calendar": ("POST", "/calendar", 10),
    "tv": ("POST", "/tv", 80),
    "doc_add": ("POST", "/doc/add", 10),
    "doc_list": ("GET", "/doc/list", 10),
    "doc_update": ("POST", "/doc/update", 10),
    "cabinet": ("POST", "/cabinet", 15),
}


BM = "/mnt/UDISK/brick-muse"
SELF_UPDATE = BM + "/bin/self_update.sh"


def self_update(mode: str, message: str) -> int:
    """Start self_update.sh on its own: installing restarts the service that runs this."""
    import os
    import subprocess
    if mode == "update" and not message.strip():
        print("message is required: say what changed and why", file=sys.stderr)
        return 1
    if not os.access(SELF_UPDATE, os.X_OK):
        print(f"{SELF_UPDATE} is missing", file=sys.stderr)
        return 1
    subprocess.Popen(["/bin/sh", SELF_UPDATE, mode, message.strip()], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(json.dumps({"started": True, "next": "call brick.self_update_status in about 90 seconds; "
                      "the connection to the Brick drops for about 20 seconds meanwhile"}))
    return 0


def self_update_status() -> int:
    try:
        with open(BM + "/state/self_update.json", encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {"result": "none", "detail": "no self-update has run yet"}
    try:
        with open(BM + "/log/self_update.log", encoding="utf-8", errors="replace") as f:
            status["log_tail"] = f.read()[-2500:]
    except OSError:
        status["log_tail"] = ""
    import fcntl
    try:
        with open(BM + "/state/self_update.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status["running"] = False
    except OSError:
        status["running"] = True
    print(json.dumps(status, ensure_ascii=False))
    return 0


STAY_MODES = {
    "always": "stays awake and online with the screen off (lets itself sleep under 15 % battery)",
    "charging": "stays awake and online only while USB power is connected",
    "off": "sleeps as stock when idle; unreachable until someone wakes it",
}


def stay_connected(params: dict) -> int:
    """Read or set stayon.sh's mode; it picks a change up within a few seconds."""
    path = BM + "/state/stay_connected"
    mode = params.get("mode")
    if mode is not None:
        if mode not in STAY_MODES:
            print(f"mode must be one of {', '.join(STAY_MODES)}", file=sys.stderr)
            return 1
        with open(path, "w") as f:
            f.write(mode + "\n")
    try:
        with open(path) as f:
            current = f.read().strip() or "always"
    except OSError:
        current = "always"
    print(json.dumps({"mode": current, "meaning": STAY_MODES.get(current, "unknown")}))
    return 0


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "stay_connected":
        raw = sys.stdin.read().strip()
        return stay_connected(json.loads(raw) if raw else {})
    if len(sys.argv) == 2 and sys.argv[1] in ("self_update", "restore_original", "self_update_status"):
        raw = sys.stdin.read().strip()
        params = json.loads(raw) if raw else {}
        if sys.argv[1] == "self_update":
            return self_update("update", str(params.get("message") or ""))
        if sys.argv[1] == "restore_original":
            return self_update("restore-factory", str(params.get("reason") or "asked for"))
        return self_update_status()
    if len(sys.argv) != 2 or sys.argv[1] not in ROUTES:
        print(f"usage: brick_cmd.py {'|'.join(ROUTES)}", file=sys.stderr)
        return 2
    method, path, timeout = ROUTES[sys.argv[1]]
    raw = sys.stdin.read().strip()
    params = json.loads(raw) if raw else {}
    data = json.dumps(params).encode() if method == "POST" else None
    request = urllib.request.Request(API + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            print(response.read().decode())
        return 0
    except urllib.error.HTTPError as err:
        try:
            message = json.loads(err.read().decode()).get("error", str(err))
        except ValueError:
            message = str(err)
        print(message, file=sys.stderr)
        return 1
    except OSError as err:
        print(f"the Brick's local service (brickd) is not answering: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
