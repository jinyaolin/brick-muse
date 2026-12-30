"""The office: the Muse screen as a small top-down room.

The owner walks Niki (the Muse's character) around with the d-pad or the left
stick. Furniture stands for things Muse can do: standing in front of a piece
and pressing A opens its menu, and each menu item is a sentence sent to Muse.
Everything Muse says appears in the message box along the bottom, typed out a
character at a time.

    A        interact, next page, choose (the filing cabinet holds documents:
             tasks dictated with Y or filed by Muse; the desk's computer hands
             one to Niki and shows its result)
    B        cancel; hold for a second on the map to leave
    Y        hold to talk (a voice note), double-tap for a voice call
    SELECT   the conversation history (the chat view)

The room and its menus are data (office.json), and Muse can add menu items of
its own (state/office_menus.json, through the brick.office_menu command).

All drawing is done here with Pillow into one frame; `tick` returns the boxes
that changed so brickd only writes those to the framebuffer. The art is drawn
by code on a 16x16 grid per tile and scaled up four times.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from i18n import T
import doctext
import floating_2048
import viewer

W, H = 1024, 768
TILE = 64
COLS, ROWS = 16, 8
MAP_H = ROWS * TILE                 # 512: the room; the message box is below it
BOX = (0, MAP_H, W, H)
P = TILE // 16                      # one art pixel
STEP_S = 0.17                       # seconds to walk one tile
TYPE_CPS = 45                       # message box typing speed
LINES_PER_PAGE = 3
FULL_LINES = 13                     # lines a page holds when the text fills the screen (X)
HOLD_TO_LEAVE_S = 1.0

# Colours.
FLOOR_A, FLOOR_B = (226, 220, 205), (218, 211, 195)
WALL, WALL_TRIM = (150, 160, 178), (112, 122, 142)
RUG_A, RUG_B = (168, 206, 196), (150, 192, 181)
INK = (38, 40, 48)
PAPER = (250, 248, 242)
SHADOW = (190, 184, 170)
HAIR, SKIN, OUTFIT, OUTFIT_DARK, PIN = (127, 119, 221), (246, 215, 184), (83, 74, 183), (60, 52, 137), (239, 159, 39)
# Only Niki herself is purple. Each helper of hers has a colour of its own (hair,
# outfit, outfit's shade, hairpin): one per work desk, one per chore.
CLONE_LOOKS = {
    0: ((232, 122, 96), (196, 84, 66), (150, 58, 46), (250, 224, 130)),         # coral
    1: ((84, 184, 176), (44, 138, 134), (30, 100, 98), (250, 190, 110)),        # teal
    2: ((240, 178, 72), (204, 136, 40), (156, 100, 26), (120, 170, 240)),       # amber
    3: ((236, 130, 178), (200, 86, 140), (150, 58, 104), (150, 226, 200)),      # pink
    "cabinet": ((120, 190, 104), (76, 148, 70), (52, 108, 50), (250, 214, 120)),     # green
    "mailbox": ((96, 164, 236), (56, 118, 200), (38, 84, 150), (250, 170, 120)),     # sky blue
    "blackboard": ((168, 176, 190), (110, 120, 138), (78, 86, 102), (240, 130, 130)),  # chalk grey
}
ACCENT, WARN, GOOD, DIM = (72, 120, 220), (224, 150, 40), (60, 160, 110), (120, 124, 136)

DIRS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}

DEFAULT_OFFICE = {
    "start": [8, 3],
    "stations": [
        {"id": "mailbox", "name": "郵筒", "kind": "mailbox", "tiles": [[1, 1]], "menu": [
            {"label": "摘要未讀信件", "prompt": "請幫我摘要信箱裡的未讀信件,只講重點,用三四句話。"},
            {"label": "有沒有重要的信", "prompt": "我的信箱裡最近有沒有需要我今天處理的重要信件?簡短回答。"},
            {"label": "請NIKI寫信", "action": "mail_write"},
            {"label": "請NIKI整理郵件", "action": "mail_tidy"},
            {"label": "上次整理結果", "action": "mail_report"}]},
        {"id": "jukebox", "name": "點唱機", "kind": "jukebox", "tiles": [[5, 4]], "menu": [
            {"label": "選頻道", "action": "jukebox"},
            {"label": "YouTube 點歌", "action": "music"},
            {"label": "音量", "action": "jukebox_volume"},
            {"label": "現在播什麼", "action": "jukebox_now"},
            {"label": "停止播放", "action": "jukebox_stop"}]},
        {"id": "calendar", "name": "行事曆", "kind": "calendar", "tiles": [[6, 0], [7, 0]], "menu": [
            {"label": "看行事曆", "action": "calendar_view"},
            {"label": "請NIKI登記行事曆", "action": "calendar_add"},
            {"label": "今天的行程", "prompt": "請報告我今天的行程,簡短列出時間和事項。"},
            {"label": "這一週", "prompt": "請簡短報告我這一週的重要行程。"},
            {"label": "下一個會議", "prompt": "我下一個會議或約會是什麼時候?簡短回答。"}]},
        {"id": "blackboard", "name": "黑板", "kind": "blackboard", "tiles": [[4, 0], [5, 0]], "menu": [
            {"label": "看目標", "action": "board"}]},
        {"id": "config", "name": "舊電腦", "kind": "oldpc", "tiles": [[15, 1]], "menu": [
            {"label": "設定", "action": "config"}]},
        {"id": "desk", "name": "辦公桌", "kind": "desk", "tiles": [[11, 2], [12, 2], [13, 2]], "menu": [
            {"label": "請NIKI做新任務", "action": "new_task"},
            {"label": "打開電腦", "action": "computer"},
            {"label": "目前進度", "action": "progress"},
            {"label": "手上有哪些工作", "prompt": "你現在手上有哪些正在進行或排定的工作?簡短列出每一項的狀況。"}]},
        {"id": "cabinet", "name": "檔案櫃", "kind": "cabinet", "tiles": [[9, 1]], "menu": [
            {"label": "打開檔案櫃", "action": "cabinet"}]},
        {"id": "arcade", "name": "遊戲機", "kind": "arcade", "tiles": [[4, 4]], "menu": [
            {"label": "2048", "action": "game_2048"},
            {"label": "知識問答", "prompt": "跟我玩知識問答。用 brick.ask 指令在我的 Brick 上一題一題出五題四選一的題目,"
             "每題等我回答後再出下一題,最後用 brick.show 告訴我答對幾題並簡短講評。"},
            {"label": "二十個問題", "prompt": "跟我玩二十個問題:我心裡已經想好一樣東西,你用 brick.ask 指令在我的 Brick 上"
             "一次問一個是非題(選項:是、不是、不確定),最多二十題,有把握時就直接猜,最後用 brick.show 公布你的答案。"}]},
        {"id": "tv", "name": "電視", "kind": "tv", "tiles": [[1, 4], [2, 4]], "menu": [
            {"label": "請NIKI找影片", "action": "tv_search"},
            {"label": "搜尋結果", "action": "tv_results"},
            {"label": "看過的影片", "action": "tv_history"}]},
        {"id": "sofa", "name": "沙發", "kind": "sofa", "tiles": [[1, 6], [2, 6]], "menu": [
            {"label": "聊聊天", "prompt": "我現在有空,跟我聊個兩三句輕鬆的話題吧。"},
            {"label": "講個笑話", "prompt": "講一個簡短的笑話。"}]},
    ],
    "decor": [{"kind": "plant", "tile": [14, 1]}, {"kind": "plant", "tile": [9, 5]},
              {"kind": "window", "tile": [3, 0]}, {"kind": "window", "tile": [10, 0]}],
    "rug": [1, 4, 5, 6],        # left, top, right, bottom (tiles, inclusive)
}
# Where a background task's Niki works: (desk's left tile, her tile). The first
# sits behind the office's own desk; the others get a desk that appears with them.
WORKER_DESKS = [((11, 2), (12, 1)), ((11, 5), (12, 4)), ((6, 6), (7, 5)), ((11, 7), (12, 6))]
STAGE_WIDTH = 230                   # pixels of a stage's text in the bubble over a worker
PORTRAIT_U = 16                     # one art pixel of the big Niki shown during a call
PORTRAIT_BOX = (296, 8, 728, 504)   # the part of the room she is redrawn in
IDLE_AFTER_S = 25                   # with no button pressed this long, Niki strolls on her own
IDLE_EMOTES = {"tv": "!", "jukebox": "♪", "mailbox": "?", "calendar": "!", "blackboard": "?", "config": "…", "desk": "…", "cabinet": "□", "arcade": "♪", "sofa": "z"}
MAX_MENU_ITEMS = 6
MENU_ROWS = 7                       # rows a menu shows at once; longer ones scroll
DOC_MARK = {"todo": "□", "working": "…", "done": "■", "failed": "×"}
DOC_STATUS = {"todo": "待辦", "working": "處理中", "done": "完成", "failed": "沒有完成"}


def stage_label(stage: str) -> str:
    """A task's stage as shown over its Niki: Muse's own words, except the one the owner must act on."""
    return T("等你核准(手機)" if "approval" in stage.lower() else stage)


def free_tile_by(office: dict, kind: str, taken: set):
    """A tile for a helper next to the furniture of this kind: the nearest one that nothing
    stands on. `taken` is everything occupied -- furniture, desks, other helpers, Niki
    herself. The room in the browser seats its helpers by this too, so both rooms put the
    same helper in the same place."""
    station = next((s for s in office["stations"] if s["kind"] == kind), None)
    if station is None:
        return None
    home = [tuple(t) for t in station["tiles"]]
    nearby = []
    for reach in (1, 2, 3):
        for hx, hy in home:
            for dx in range(-reach, reach + 1):
                for dy in range(-reach, reach + 1):
                    tile = (hx + dx, hy + dy)
                    if (0 <= tile[0] < COLS and 1 <= tile[1] < ROWS and tile not in taken
                            and tile not in nearby):
                        # beside it first (right, left, below, above), then the corners, then further
                        nearby.append(tile)
        if nearby:
            break
    hx, hy = home[0]
    nearby.sort(key=lambda t: (abs(t[0] - hx) + abs(t[1] - hy), t[1] != hy, t[0] < hx))
    return nearby[0] if nearby else None


def load_office(path: Path, extras_path: Path) -> dict:
    """The room's definition with Muse's own menu items merged in."""
    office = DEFAULT_OFFICE
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict) and isinstance(loaded.get("stations"), list):
            office = {**DEFAULT_OFFICE, **loaded}
    except (OSError, ValueError):
        pass
    office = json.loads(json.dumps(office))     # a copy we may add to
    try:
        extras = json.loads(extras_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        extras = {}
    for station in office["stations"]:
        for item in extras.get(station["id"], []) if isinstance(extras, dict) else []:
            if (isinstance(item, dict) and isinstance(item.get("label"), str)
                    and isinstance(item.get("prompt"), str) and len(station["menu"]) < MAX_MENU_ITEMS):
                station["menu"].append({"label": item["label"][:14], "prompt": item["prompt"][:600]})
    return office


class Office:
    def __init__(self, font, wrap, hooks, office: dict) -> None:
        """`font(size)` and `wrap(text, font, width)` come from the chat screen;
        `hooks` is brickd: ask_muse(prompt), progress_text(), call_state(), unread()."""
        self.font, self.wrap, self.hooks = font, wrap, hooks
        self.office = office
        self.blocked: set = set()
        self.station_at: dict = {}
        for station in office["stations"]:
            for x, y in station["tiles"]:
                self.blocked.add((x, y))
                self.station_at[(x, y)] = station
        for item in office.get("decor", []):
            if item["kind"] == "plant":
                self.blocked.add(tuple(item["tile"]))
        # The work desks are furniture too: always there, whether a task is being
        # done at one, lies finished on it, or it stands empty.
        self.desk_stations: dict = {}
        for slot, ((dx, dy), seat) in enumerate(WORKER_DESKS):
            station = {"kind": "worker", "slot": slot, "worker": None, "parked": None}
            self.desk_stations[slot] = station
            # (The seat in front of a desk is floor like any other until a clone sits
            # there: _seat_workers closes it then, and opens it when she is done.)
            for tile in ([] if slot == 0 else [(dx, dy), (dx + 1, dy), (dx + 2, dy)]):
                self.blocked.add(tile)
                self.station_at.setdefault(tile, station)   # the office's own desk stays itself
        self.base_blocked, self.base_station_at = set(self.blocked), dict(self.station_at)
        self.workers: list = []         # background tasks at their desks
        self.helpers: list = []         # Niki's helpers standing by their furniture
        self.helper_tiles: dict = {}    # helper key -> the tile she stands on
        self.worker_slots: tuple = ((), ())     # (desks in use, helpers present)
        self.x, self.y = office.get("start", [8, 3])
        self.facing = "down"
        self.move_from = None           # (x, y) while a step is in progress
        self.move_t = 0.0
        self.clock = 0.0
        self.entries: list = []         # waiting messages: (speaker, text)
        self.pages: list = []           # the current message, as pages of lines
        self.page = 0
        self.typed = 0.0
        self.speaker = ""
        self.lines: list = []           # the current message, wrapped
        self.full = False               # the text fills the screen (X while reading)
        self.calendar = None            # {"view": month|week|day, "day": date, "top": first event shown}: the wall calendar, open
        self.game = None                # {"game": Game2048, "backdrop": the darkened room or None}: 2048, open in its window
        self.pairing = False            # the pairing screen is open (what it shows is the daemon's: hooks.pairing_view)
        self.menu = None                # {"title", "options", "index", "done"}
        self.image = None               # a picture shown over the room
        self.image_path = None          # the file it came from: A opens it over the whole screen
        self.image_caption = ""         # what was said with it, shown as the viewer's heading
        self.viewer = None              # viewer.View: that picture being read, filling the screen
        self.viewer_loading = None      # (kind, what, caption) waiting: reading a big picture, or
                                        # laying out a long document, holds this thread for a moment
        self._loading_drawn = False
        self._held_since = None         # when the direction held now was first held (the viewer's scrolling)
        self._held_dir = None
        self.mood = "idle"              # idle | thinking | listening
        self.b_held_since = None
        self.leave = False
        self.frame = Image.new("RGB", (W, H), INK)
        self.background = self._draw_room()
        self.frame.paste(self.background, (0, 0))
        self._last_sprite_box = None
        self._last_signature = None
        self._dirty_all = True
        self.sent_by_muse = False       # the walk in `route` is one Muse asked for
        self.route: list = []           # tiles Niki is walking through by herself
        self.route_end = None           # (facing, emote) for when she gets there
        self.goal = None                # (station id or None, emote) asked for by Muse
        self.last_input = 0.0
        self.next_stroll = IDLE_AFTER_S
        self.emote_text, self.emote_until = "", 0.0
        self._call_backdrop = None      # (the room it was made from, the picture)
        self._mouth = 0.0               # smoothed loudness of Niki's voice
        self._nod = 0.0                 # ... and of the owner's

    # -- Messages -------------------------------------------------------------

    def say(self, speaker: str, text: str) -> None:
        self.entries.append((T(speaker), T(text)))      # in the owner's language, where it is the Brick's own text
        if not self.pages:
            self._next_entry()

    def show_image(self, picture: Image.Image, caption: str = "", path: str | None = None) -> None:
        self.image, self.image_path, self.image_caption = picture, path, caption or ""
        if caption:
            self.say("Niki", caption)

    def _next_entry(self) -> None:
        self.pages, self.page, self.typed = [], 0, 0.0
        if not self.entries:
            if self.full:
                self.full, self._dirty_all, self._last_signature = False, True, None
            return
        self.speaker, text = self.entries.pop(0)
        self.lines = self.wrap(text, self.font(32), W - 2 * 56)
        self._paginate(0)

    def _passing(self) -> bool:
        """A one-line message: it goes away by itself and does not stop Niki walking."""
        return bool(self.pages) and len(self.lines) == 1 and not self.full and self.image is None

    def _paginate(self, first_line: int) -> None:
        """Cut the message into pages for the box or the whole screen, opening the
        page that holds line `first_line`."""
        per = FULL_LINES if self.full else LINES_PER_PAGE
        self.pages = [self.lines[i:i + per] for i in range(0, len(self.lines), per)] or [[""]]
        self.page = min(first_line // per, len(self.pages) - 1)

    def _toggle_full(self) -> None:
        first = self.page * (FULL_LINES if self.full else LINES_PER_PAGE)
        self.full = not self.full
        self._paginate(first)
        self.typed = float(self._page_length())
        self._dirty_all, self._last_signature = True, None

    def _page_length(self) -> int:
        return sum(len(line) for line in self.pages[self.page]) if self.pages else 0

    def open_menu(self, title: str, options: list, done) -> None:
        self.menu = {"title": T(title), "options": [T(option) for option in options], "index": 0, "done": done}

    # -- Input ----------------------------------------------------------------

    def button(self, name: str, down: bool) -> None:
        """A, B, up or down (the last two only matter in a menu)."""
        self.last_input = self.clock
        if name in ("A", "B") and down:
            self.route = []
        if name == "B":
            self.b_held_since = (self.clock if down and not (self.menu or self.pages or self.image or self.calendar
                                                             or self.pairing or self.game or self.viewer) else None)
        if not down:
            return
        if self.pairing and not self.menu and not self.pages:
            self._pairing_key(name)
            return
        if self.calendar and not self.menu and not self.pages and self.hooks.current_ask() is None:
            self._calendar_key(name)
            return
        if self.game and not self.menu and not self.pages and self.hooks.current_ask() is None:
            self._game_key(name)
            return
        if self.viewer is not None and not self.menu and not self.pages:
            self._viewer_key(name)
            return
        ask = self.hooks.current_ask()
        if ask is not None:
            options = ask["options"]
            ask.setdefault("index", 0)
            if name in ("up", "down"):
                ask["index"] = (ask["index"] + (1 if name == "down" else -1)) % len(options)
            elif name == "A" and self._typing_done():
                self.hooks.answer_ask(ask["index"])
            elif name == "A":
                self.typed = self._page_length()
            elif name == "B":
                self.hooks.answer_ask(None)
            return
        if self.menu:
            menu = self.menu
            if name in ("up", "down"):
                menu["index"] = (menu["index"] + (1 if name == "down" else -1)) % len(menu["options"])
            elif name in ("A", "B"):
                self.menu = None
                menu["done"](menu["index"] if name == "A" else None)
            return
        if self.image is not None and name in ("A", "B") and not self.pages:
            if name == "A" and self.image_path:         # A: read it over the whole screen
                self._open_viewer()
            else:
                self.image, self.image_path, self.image_caption = None, None, ""
            return
        if self.pages:
            if name == "X":
                self._toggle_full()
            elif name == "B":                         # stop reading (the picture goes with it)
                self.image = None
                self._next_entry()
            elif name in ("up", "down") and len(self.pages) > 1:
                turned = max(0, min(len(self.pages) - 1, self.page + (1 if name == "down" else -1)))
                if turned != self.page:             # a page turned to is shown whole, not typed
                    self.page, self.typed = turned, float(sum(len(line) for line in self.pages[turned]))
            elif name == "A":
                if not self._typing_done():
                    self.typed = self._page_length()
                elif self.page + 1 < len(self.pages):
                    self.page, self.typed = self.page + 1, 0.0
                else:
                    self._next_entry()
            return
        if name == "A":
            station = self.facing_station()
            if station:
                self._open_station(station)

    def _typing_done(self) -> bool:
        return not self.pages or self.typed >= self._page_length()

    def facing_station(self):
        dx, dy = DIRS[self.facing]
        return self.station_at.get((self.x + dx, self.y + dy))

    def _needs_approval(self, who: dict) -> bool:
        """Muse is waiting for the owner's go-ahead. The answer can only be given in
        the Muse app (Muse offers a gadget no way to give it); what is being asked
        is shown here, so the owner knows what they are about to allow."""
        detail = who.get("approval") or ""
        if not detail and "approval" not in who.get("stage", "").lower():
            return False
        self.say("Niki", f"「{who['title']}」有一步要你核准,我才能繼續。"
                 + (f"\n{detail}\n" if detail else "")
                 + "核准的按鈕在手機的 Muse App 裡(Muse 沒有開放從 Brick 核准)。App 的核准卡如果有「一律允許」這類選項,選它之後同樣的事就不用再問。")
        return True

    def _open_station(self, station: dict) -> None:
        if station.get("kind") == "desk":               # the task at the office's own desk has a question
            asking = next((w for w in self.workers if w["slot"] == 0 and w.get("asking")), None)
            if asking and self.hooks.open_ask(asking["id"]):
                return
            waiting = next((w for w in self.workers if w["slot"] == 0), None)
            if waiting and self._needs_approval(waiting):
                return
        if station.get("kind") == "helper":             # one of Niki's helpers at work
            helper = station["helper"]
            if self._needs_approval(helper):
                return
            if not self.hooks.open_ask(helper["key"]):  # her question, if she has one
                self.say("Niki", f"我正在{helper['title']}:{helper['stage']}。")
            return
        if station.get("kind") == "worker":             # a work desk: the task at it, or on it
            worker, parked = station.get("worker"), station.get("parked")
            if worker is None and parked is None:
                self.say("Niki", "這張桌子空著。交辦新工作時,我的分身會坐到這裡做。")
                return
            if worker and (self.hooks.open_ask(worker["id"]) or self._needs_approval(worker)):
                return                                  # the task is waiting for an answer
            wanted = (worker or parked)["id"]
            document = next((d for d in self.hooks.documents() if d["id"] == wanted), None)
            if document:
                if worker:
                    self.say("Niki", f"我正在做「{worker['title']}」:{stage_label(worker['stage'])}。")
                self._open_document(document, "computer")
            return
        items = station["menu"]

        def chosen(index) -> None:
            if index is None or index >= len(items):
                return
            item = items[index]
            if item.get("action") == "progress":
                self.say("Niki", self.hooks.progress_text())
            elif item.get("action") == "new_task":
                self.hooks.listen_now("task")       # listening at once: say the task, then A
            elif item.get("action") in ("cabinet", "computer"):
                self._open_documents(item["action"])
            elif item.get("action") == "jukebox":
                self._open_jukebox()
            elif item.get("action") == "mail_tidy":
                busy = self.hooks.organizing("mail")
                if busy:
                    self.say("Niki", f"我正在整理郵件:{busy}。")
                else:
                    self.hooks.tidy_mail()
                    self.say("Niki", "好,我來整理信箱。分好類會先問你要不要套用標籤。")
            elif item.get("action") == "mail_report":
                self.say("Niki", self.hooks.mail_report() or "還沒有整理過。選「整理郵件」我就開始。")
            elif item.get("action") == "game_2048":
                self._open_game()
            elif item.get("action") == "calendar_view":
                self._open_calendar()
            elif item.get("action") == "calendar_add":
                self.hooks.listen_now("calendar")   # listening at once: say what and when, then A
            elif item.get("action") == "config":
                self._open_config()
            elif item.get("action") == "board":
                self._open_board()
            elif item.get("action") == "mail_write":
                self.hooks.listen_now("mail")       # say who it is for and what about, then A
            elif item.get("action") == "tv_search":
                self.hooks.listen_now("tv")         # listening at once: say what to watch, then A
            elif item.get("action") == "tv_results":
                self.show_tv_results()
            elif item.get("action") == "tv_history":
                self._open_tv_list("看過的影片", self.hooks.tv_history())
            elif item.get("action") == "music":
                self._open_music()
            elif item.get("action") == "jukebox_volume":
                self._open_volume()
            elif item.get("action") == "jukebox_now":
                state = self.hooks.jukebox_state()
                if "title" not in state:
                    self.say("Niki", "點唱機現在沒有在播。")
                else:
                    self.say("Niki", f"♪ {state['title']}" + (f":{state['now']}" if state.get("now") else "")
                             + ("(通話中先暫停)" if state.get("paused_for_call") else ""))
            elif item.get("action") == "jukebox_stop":
                self.hooks.jukebox_stop()
                self.say("Niki", "音樂停了。")
            elif item.get("prompt"):
                self.hooks.ask_muse(item["prompt"], item["label"])

        if len(items) == 1 and items[0].get("action"):
            chosen(0)       # nothing to choose between
        else:
            self.open_menu(station["name"], [item["label"] for item in items] + ["離開"], chosen)

    def show_tv_results(self) -> None:
        """The last search, as a menu to pick from (also opened by Muse's brick.tv search)."""
        query, results = self.hooks.tv_results()
        if not results:
            self.say("Niki", "還沒有搜尋結果。選「請NIKI找影片」,或直接叫我找。")
            return
        self._open_tv_list(f"電視:{query}"[:26], results)

    def _open_tv_list(self, title: str, videos: list) -> None:
        if not videos:
            self.say("Niki", "還沒有看過的影片。")
            return

        def label(video: dict) -> str:
            seconds = int(video.get("duration") or 0)
            length = f"{seconds // 60}:{seconds % 60:02d}" if seconds else "直播"
            name, font = video["title"], self.font(32)
            while len(name) > 4 and font.getlength(name) > 560:
                name = name[:-2] + "…"
            return f"{name}  {length}"

        def chosen(index) -> None:
            if index is None or index >= len(videos):
                return
            video = videos[index]
            start = float(video.get("pos") or 0)
            self.hooks.tv_play(video, start)    # the message box says it is loading until it starts

        self.pages, self.entries = [], []       # a list from Muse replaces what was being read
        self.open_menu(title, [label(v) for v in videos] + ["離開"], chosen)
        self.menu["wide"] = True

    def _open_volume(self) -> None:
        """The jukebox's own loudness, changed as it plays; B when it sounds right."""
        now = self.hooks.jukebox_state().get("volume", 60)

        def chosen(index) -> None:
            if index is None or index > 1:
                return
            self.hooks.jukebox_volume(now + (10 if index == 0 else -10))
            self._open_volume()
            self.menu["index"] = index          # stay on the same choice to press again

        bar = "■" * (now // 10) + "□" * (10 - now // 10)
        self.open_menu(f"音量 {now}%  {bar}", ["大聲一點", "小聲一點", "好了"], chosen)

    def _open_music(self) -> None:
        """Songs from YouTube, played by the Brick itself: found by voice, picked from
        a list, and the list plays on from the song picked."""
        state = self.hooks.music_state()
        query, results, queue = self.hooks.music_songs()
        entries = [("請NIKI找歌", "find")]
        if state.get("song"):
            entries += [("繼續播放" if state["paused"] else "暫停", "pause"), ("下一首", "next"), ("上一首", "prev")]
        if queue:
            entries.append((f"播放清單({len(queue)} 首)", "queue"))
        if results and results != queue:
            entries.append((f"上次找的:{query}"[:16], "results"))
        entries.append(("返回", "back"))

        def chosen(index) -> None:
            action = entries[index][1] if index is not None else "back"
            if action == "find":
                self.hooks.listen_now("music")      # listening at once: say what to hear, then A
            elif action == "pause":
                self.hooks.music_pause()
            elif action in ("next", "prev"):
                self.hooks.music_step(1 if action == "next" else -1)
            elif action == "queue":
                self._open_songs("播放清單", queue, state.get("number"))
            elif action == "results":
                self._open_songs(f"點歌:{query}"[:26], results, None)

        title = "點唱機:YouTube"
        if state.get("song"):
            title = f"♪ {state['song']}"[:26]
        self.open_menu(title, [label for label, _ in entries], chosen)

    def show_songs(self) -> None:
        """The last search, to pick a song from (also opened by Muse's brick.jukebox songs)."""
        query, results, _ = self.hooks.music_songs()
        self.pages, self.entries = [], []
        self._open_songs(f"點歌:{query}"[:26], results, None)

    def _open_songs(self, title: str, songs: list, playing) -> None:
        if not songs:
            self.say("Niki", "還沒有找過歌。選「請NIKI找歌」。")
            return

        def label(number: int, song: dict) -> str:
            seconds = int(song.get("duration") or 0)
            length = f"  {seconds // 60}:{seconds % 60:02d}" if seconds else ""
            return ("♪ " if playing == number + 1 else "") + f"{song['title'][:22]}{length}"

        def chosen(index) -> None:
            if index is not None and index < len(songs):
                self.hooks.music_play(index, songs)     # this one, and the list goes on after it

        self.open_menu(title, [label(n, song) for n, song in enumerate(songs)] + ["返回"], chosen)

    def _open_config(self) -> None:
        """The old computer in the corner: the Brick's settings for Niki."""
        now = self.hooks.settings()
        entries = [(f"Muse 連線:{self.hooks.link_summary()}", "link"),
                   (f"語言:{now['languages'][now['language']]}", "language"),
                   (f"開機自動開啟 Muse:{'開' if now['autostart'] else '關'}", "autostart"), ("離開", "leave")]

        def chosen(index) -> None:
            action = entries[index][1] if index is not None else "leave"
            if action == "link":
                self._open_link()
            elif action == "language":
                self._open_languages()
            elif action == "autostart":
                self.hooks.set_autostart(not now["autostart"])
                self._open_config()

        self.open_menu("舊電腦:設定", [label for label, _ in entries], chosen)

    # -- The link to Muse: its state, pairing, unpairing -------------------------

    def _open_link(self) -> None:
        paired = self.hooks.paired()
        entries = [("檢查連線", "check"), ("重新配對(換一個 Muse)" if paired else "配對這台 Brick", "pair")]
        if paired:
            entries.append(("解除配對", "unpair"))
        entries.append(("返回", "back"))

        def chosen(index) -> None:
            action = entries[index][1] if index is not None else "back"
            if action == "check":
                self.say("系統", "檢查連線中…")
                self.hooks.link_check()
            elif action == "pair" and paired:
                self._confirm("重新配對?這台 Brick 會改看新配對的 Muse 的資料;現在的資料會留著,配對回來就看得到。",
                              "開始配對", self._open_pairing)
            elif action == "pair":
                self._open_pairing()
            elif action == "unpair":
                self._confirm("解除配對?這個 Muse 的資料會收起來,再配對回來才看得到。", "解除配對", self._unpair)
            else:
                self._open_config()

        self.open_menu(f"Muse 連線:{self.hooks.link_summary()}", [label for label, _ in entries], chosen)

    def _confirm(self, question: str, yes: str, then) -> None:
        def chosen(index) -> None:
            if index == 0:
                then()
            else:
                self._open_link()

        self.open_menu(question, [yes, "不要"], chosen)

    def _unpair(self) -> None:
        self.say("系統", "已解除配對,Muse 會重新啟動。")
        self.hooks.unpair()

    def _open_pairing(self, start: bool = True) -> None:
        """The pairing screen over the whole room. `start`: open Bluetooth setup at once
        (asked for from the menu); otherwise it waits for A (a Brick found unpaired)."""
        self.pairing, self._dirty_all = True, True
        if start:
            self.hooks.pairing_start()

    def _pairing_key(self, name: str) -> None:
        phase = self.hooks.pairing_view().get("phase")
        if name == "A" and phase in ("idle", "failed"):
            self.hooks.pairing_start()
        elif name == "B" and phase != "paired":
            if phase in ("opening", "waiting"):
                self.hooks.pairing_cancel()
            self.pairing, self._dirty_all, self._last_signature = False, True, None

    def _draw_pairing(self, view: dict) -> None:
        draw = ImageDraw.Draw(self.frame)
        draw.rectangle((0, 0, W, H), fill=INK)
        panel(draw, (12, 10, W - 12, H - 10))
        big, mid, small = self.font(40), self.font(30), self.font(24)
        phase, left, y = view.get("phase"), 64, 44
        draw.text((left, y), T("配對 Muse"), font=big, fill=INK)
        y += 84

        def lines(texts, font=mid, fill=INK, gap=14) -> None:
            nonlocal y
            for text in texts:
                for line in self.wrap(T(text), font, W - 2 * left):
                    draw.text((left, y), line, font=font, fill=fill)
                    y += font.size + gap
        if phase == "idle":
            lines(["這台 Brick 還沒有和 Muse 配對。" if not self.hooks.paired() else "準備配對。",
                   "配對時 Brick 會打開藍牙,讓手機上的 Muse App 找到它。"])
            hint = "A 開始配對   B 離開"
        elif phase == "opening":
            lines(["正在打開藍牙…"])
            hint = "B 取消"
        elif phase == "waiting":
            lines(["1. 在手機打開 Muse App", "2. 到裝置設定,選擇新增裝置", "3. 選這台 Brick:"])
            draw.rounded_rectangle((left, y, W - left, y + 84), radius=14, fill=ACCENT)
            name = view.get("name") or "Brick"
            draw.text(((W - big.getlength(name)) / 2, y + 16), name, font=big, fill=PAPER)
            y += 110
            left_s = int(view.get("left", 0))
            lines([f"剩下 {left_s // 60} 分 {left_s % 60:02d} 秒"], font=mid, fill=ACCENT)
            if self.hooks.paired():
                lines(["取消的話,原本的配對不會變。"], font=small, fill=DIM)
            hint = "B 取消"
        elif phase == "paired":
            lines(["配對成功!"], font=big, fill=GOOD)
            lines(["Muse 正在重新啟動,換成這個 Muse 的資料。", "畫面回到主選單後,請再開一次 Muse。"])
            hint = ""
        else:
            lines(["配對沒有完成"], font=big, fill=WARN)
            lines([view.get("error") or ""] + (["原本的配對不會變。"] if self.hooks.paired() else []))
            hint = "A 再試一次   B 離開"
        if hint:
            draw.text((left, H - 76), T(hint), font=small, fill=DIM)

    def _open_languages(self) -> None:
        now = self.hooks.settings()
        codes = list(now["languages"])
        hello = {"zh-TW": "好,之後我用繁體中文跟你說話。", "en": "OK! I'll talk to you in English from now on.",
                 "ja": "はい、これからは日本語でお話ししますね。", "ko": "네, 이제부터 한국어로 이야기할게요."}

        def chosen(index) -> None:
            if index is None or index >= len(codes):
                self._open_config()
                return
            self.hooks.set_language(codes[index])
            self.say("Niki", hello.get(codes[index], "OK."))

        self.open_menu("Niki 說的語言", [("● " if code == now["language"] else "  ") + now["languages"][code]
                                     for code in codes] + ["返回"], chosen)

    # -- 2048, in a window over the room ------------------------------------------

    def _open_game(self) -> None:
        """The arcade machine's own game. It runs here on the Brick, nothing is sent to
        Muse; the game and the best score are kept, so B only puts it down."""
        self.game = {"game": floating_2048.Game2048(self.hooks.game_load()), "backdrop": None, "base": None, "moved_at": None}
        self._dirty_all = True

    def _game_key(self, name: str) -> None:
        game = self.game["game"]
        status = game.status
        if name == "B":
            self.hooks.game_save(game.saved())
            self.game, self._dirty_all, self._last_signature = None, True, None
        elif name in ("up", "down", "left", "right"):
            if game.slide(name):                        # a move made while the last one is still sliding cuts it short
                self.game["moved_at"] = self.clock
                if game.status != "playing":
                    self.hooks.game_save(game.saved())  # the end of a game: the best score is safe
        elif name == "A" and status == "won":
            game.kept_going = True
        elif name == "A" and status == "over":
            game.new_game()
        elif name == "X" and status == "won":
            game.new_game()
        elif name == "X" and status == "playing":
            def chosen(index) -> None:
                if index == 0:
                    game.new_game()

            self.open_menu("重新開始?", ["重新開始", "繼續玩"], chosen)

    # -- A picture over the whole screen ------------------------------------------

    def _open_viewer(self) -> None:
        """The picture Niki sent, filling the screen, to scroll and zoom. Reading in a big
        one takes a second or two and holds this thread, so the screen says so first:
        `tick` loads it on the frame after the notice has gone out."""
        self.viewer_loading = ("picture", self.image_path, self.image_caption)
        self._loading_drawn = False
        self.image, self._dirty_all, self._held_since = None, True, None

    def show_document(self, text: str, caption: str = "") -> None:
        """Markdown or plain text, typeset here and read full screen. Nothing is asked
        of Muse and nothing is drawn on her side: a note already on the Brick opens as
        fast as the button is pressed."""
        self.viewer_loading = ("text", str(text or ""), caption)
        self._loading_drawn = False
        self.image, self.image_path = None, None
        self.menu, self.pages = None, []
        self._dirty_all, self._last_signature, self._held_since = True, None, None

    def _load_viewer(self) -> None:
        kind, what, caption = self.viewer_loading
        self.viewer_loading, self._loading_drawn = None, False
        try:
            view = (viewer.document(doctext.render(what, self.font, caption), caption) if kind == "text"
                    else viewer.load(what, caption))
        except Exception as err:                        # gone, truncated, too big, or not a picture
            self.image_path, self.image_caption = None, ""
            self._dirty_all, self._last_signature = True, None
            self.say("系統", T("這張圖打不開:{0}").format(str(err)[:80]) if kind == "picture"
                     else T("這份文件排不出來:{0}").format(str(err)[:80]))
            return
        view.shown_at = self.clock
        self.viewer, self._dirty_all, self._held_since = view, True, None

    def _viewer_key(self, name: str) -> None:
        view = self.viewer
        if name == "B":
            view.close()
            self.viewer, self.image_path, self.image_caption = None, None, ""
            self._dirty_all, self._last_signature, self._held_since = True, None, None
        elif name == "A":
            if view.page_on():
                self._dirty_all = True
            else:                                       # the end of it: once more closes
                view.shown_at = self.clock
                self._dirty_all = True
        elif name == "X":
            view.zoom_on()
            view.shown_at = self.clock
            self._dirty_all = True
        # up/down/left/right are not read here: tick() scrolls from the held direction,
        # which covers the d-pad and the stick alike.

    def _viewer_tick(self, dt: float, held: str | None) -> None:
        if held is None:
            self._held_since = None
            return
        if self._held_since is None or self._held_dir != held:
            self._held_since, self._held_dir = self.clock, held
        if self.viewer.scroll(held, dt, self.clock - self._held_since):
            self._dirty_all = True

    # -- The wall calendar ------------------------------------------------------

    WEEKDAYS = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")
    EVENT_COLOURS = ((74, 134, 232), (60, 160, 120), (226, 132, 60), (190, 96, 190), (204, 82, 82), (70, 160, 190))

    def _open_calendar(self) -> None:
        """The calendar over the whole screen: a month, a week or a day of the owner's
        events, as Niki last read them (she reads them again when they are old)."""
        from datetime import date
        self.calendar = {"view": "month", "day": date.today(), "top": 0}
        self.hooks.calendar_sync(only_if_stale=True)
        self._dirty_all = True

    def _calendar_key(self, name: str) -> None:
        from datetime import timedelta
        view = self.calendar
        if name == "B":
            self.calendar, self._dirty_all, self._last_signature = None, True, None
            return
        if name == "X":                                 # month -> week -> day -> month
            view["view"] = {"month": "week", "week": "day", "day": "month"}[view["view"]]
            view["top"] = 0
        elif name == "A":
            if view["view"] == "day":
                self.hooks.calendar_sync()
            else:
                view["view"], view["top"] = "day", 0
        elif name in ("left", "right"):
            view["day"] += timedelta(days=1 if name == "right" else -1)
            view["top"] = 0
        elif name in ("up", "down"):
            if view["view"] == "day":                   # through a long day's events
                view["top"] = max(0, view["top"] + (1 if name == "down" else -1))
            else:
                view["day"] += timedelta(days=7 if name == "down" else -7)
        elif name in ("L1", "R1"):
            step = 30 if view["view"] == "month" else 7 if view["view"] == "week" else 1
            view["day"] += timedelta(days=step if name == "R1" else -step)

    def _events_by_day(self) -> dict:
        """{date: [event]} with an event of several days on each of them."""
        from datetime import datetime, timedelta
        days: dict = {}
        for event in self.hooks.calendar_events():
            try:
                start = datetime.strptime(event["start"], "%Y-%m-%dT%H:%M")
                end = datetime.strptime(event["end"], "%Y-%m-%dT%H:%M")
            except (KeyError, ValueError):
                continue
            last = end.date() - timedelta(days=1) if (end > start and end.time().hour == 0 and end.time().minute == 0) else end.date()
            day = start.date()
            for _ in range(40):
                days.setdefault(day, []).append(dict(event, begins=start, ends=end))
                if day >= last:
                    break
                day += timedelta(days=1)
        return days

    def _event_colour(self, event: dict) -> tuple:
        return self.EVENT_COLOURS[sum(map(ord, event["title"])) % len(self.EVENT_COLOURS)]

    def _fit(self, text: str, font, width: int) -> str:
        if font.getlength(text) <= width:
            return text
        while len(text) > 1 and font.getlength(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _draw_calendar(self) -> None:
        from datetime import date, timedelta
        view, today = self.calendar, date.today()
        day, days = view["day"], self._events_by_day()
        draw = ImageDraw.Draw(self.frame)
        draw.rectangle((0, 0, W, H), fill=INK)
        panel(draw, (12, 10, W - 12, H - 10))
        left, right, top = 36, W - 36, 24
        big, mid, small, tiny = self.font(34), self.font(24), self.font(20), self.font(17)
        # heading: what is shown, the three views, how fresh it is
        if view["view"] == "day":
            heading = T(f"{day.year} 年 {day.month} 月 {day.day} 日") + "  " + T(self.WEEKDAYS[day.weekday()])
        else:
            heading = T(f"{day.year} 年 {day.month} 月")
        draw.text((left, top), heading, font=big, fill=INK)
        x = right
        for key in ("day", "week", "month"):
            label = T({"day": "日檢視", "week": "週檢視", "month": "月檢視"}[key])
            width = int(mid.getlength(label)) + 28
            x -= width
            on = view["view"] == key
            draw.rounded_rectangle((x, top + 2, x + width - 8, top + 40), radius=10, fill=ACCENT if on else PAPER,
                                   outline=ACCENT, width=2)
            draw.text((x + 10, top + 6), label, font=mid, fill=PAPER if on else ACCENT)
        syncing, synced = self.hooks.organizing("cal"), self.hooks.calendar_synced()
        if syncing:
            status = T("NIKI 正在讀行事曆…")
        elif not synced:
            status = T("還沒有讀過行事曆")
        else:
            minutes = max(0, int((time.time() - synced) / 60))
            status = T("剛剛更新") if minutes < 2 else T(f"{minutes} 分鐘前更新") if minutes < 120 else T(f"{minutes // 60} 小時前更新")
        draw.text((left, top + 46), status, font=tiny, fill=WARN if syncing else DIM)
        grid_top, grid_bottom = top + 78, H - 74

        def clock_of(event, on: date) -> str:
            if event["all_day"] or (event["begins"].date() < on):
                return T("整天") if event["all_day"] else "…"
            return event["begins"].strftime("%H:%M")

        if view["view"] == "month":
            first = day.replace(day=1)
            start = first - timedelta(days=first.weekday())
            weeks = 6 if (start + timedelta(days=35)).month == day.month else 5
            cell_w, head_h = (right - left) / 7, 30
            cell_h = (grid_bottom - grid_top - head_h) / weeks
            for column, name in enumerate(self.WEEKDAYS):
                colour = (204, 82, 82) if column >= 5 else DIM
                draw.text((left + column * cell_w + 8, grid_top), T(name), font=small, fill=colour)
            for index in range(weeks * 7):
                cell = start + timedelta(days=index)
                x0, y0 = left + (index % 7) * cell_w, grid_top + head_h + (index // 7) * cell_h
                inside = cell.month == day.month
                fill = (255, 253, 247) if inside else (238, 235, 226)
                draw.rectangle((x0, y0, x0 + cell_w - 3, y0 + cell_h - 3), fill=fill,
                               outline=ACCENT if cell == day else (214, 208, 196), width=4 if cell == day else 1)
                number = str(cell.day)
                if cell == today:
                    draw.ellipse((x0 + 5, y0 + 4, x0 + 37, y0 + 34), fill=ACCENT)
                    draw.text((x0 + 21 - small.getlength(number) / 2, y0 + 6), number, font=small, fill=PAPER)
                else:
                    draw.text((x0 + 10, y0 + 6), number, font=small,
                              fill=(204, 82, 82) if index % 7 >= 5 and inside else INK if inside else DIM)
                events = days.get(cell, [])
                room = max(1, int((cell_h - 40) // 22))
                for row, event in enumerate(events[:room]):
                    if row == room - 1 and len(events) > room:
                        draw.text((x0 + 10, y0 + 36 + row * 22), f"+{len(events) - row}", font=tiny, fill=DIM)
                        break
                    colour = self._event_colour(event)
                    draw.rounded_rectangle((x0 + 5, y0 + 37 + row * 22, x0 + cell_w - 8, y0 + 56 + row * 22), radius=5,
                                           fill=colour if inside else (190, 190, 190))
                    draw.text((x0 + 9, y0 + 36 + row * 22), self._fit(event["title"], tiny, int(cell_w) - 20),
                              font=tiny, fill=PAPER)
            chosen = days.get(day, [])
            footer = (T(f"{day.month} 月 {day.day} 日") + ":" + (" · ".join(f"{clock_of(e, day)} {e['title']}" for e in chosen[:3])
                      if chosen else T("沒有行程")))
        elif view["view"] == "week":
            start = day - timedelta(days=day.weekday())
            cell_w = (right - left) / 7
            for column in range(7):
                cell = start + timedelta(days=column)
                x0 = left + column * cell_w
                draw.rectangle((x0, grid_top, x0 + cell_w - 3, grid_bottom), fill=(255, 253, 247),
                               outline=ACCENT if cell == day else (214, 208, 196), width=4 if cell == day else 1)
                draw.rectangle((x0 + 1, grid_top + 1, x0 + cell_w - 4, grid_top + 58),
                               fill=ACCENT if cell == today else (236, 232, 222))
                ink = PAPER if cell == today else (204, 82, 82) if column >= 5 else INK
                draw.text((x0 + 10, grid_top + 4), T(self.WEEKDAYS[column]), font=tiny, fill=ink)
                draw.text((x0 + 10, grid_top + 24), f"{cell.month}/{cell.day}", font=mid, fill=ink)
                events = days.get(cell, [])
                room = int((grid_bottom - grid_top - 66) // 66)
                for row, event in enumerate(events[:room]):
                    y0 = grid_top + 66 + row * 66
                    if row == room - 1 and len(events) > room:
                        draw.text((x0 + 10, y0 + 4), f"+{len(events) - row}", font=small, fill=DIM)
                        break
                    draw.rounded_rectangle((x0 + 5, y0, x0 + cell_w - 8, y0 + 60), radius=8, fill=self._event_colour(event))
                    draw.text((x0 + 11, y0 + 4), clock_of(event, cell), font=tiny, fill=PAPER)
                    draw.text((x0 + 11, y0 + 28), self._fit(event["title"], small, int(cell_w) - 26), font=small, fill=PAPER)
            footer = T(f"{day.month} 月 {day.day} 日") + ":" + (T(f"{len(days.get(day, []))} 個行程") if days.get(day) else T("沒有行程"))
        else:
            events = days.get(day, [])
            room = int((grid_bottom - grid_top) // 86)
            view["top"] = max(0, min(view["top"], max(0, len(events) - room)))
            if not events:
                text = T("這一天沒有行程。")
                draw.text(((W - mid.getlength(text)) / 2, (grid_top + grid_bottom) / 2 - 20), text, font=mid, fill=DIM)
            for row, event in enumerate(events[view["top"]:view["top"] + room]):
                y0 = grid_top + row * 86
                colour = self._event_colour(event)
                draw.rounded_rectangle((left, y0, right, y0 + 78), radius=12, fill=(255, 253, 247), outline=(214, 208, 196))
                draw.rounded_rectangle((left, y0, left + 12, y0 + 78), radius=6, fill=colour)
                if event["all_day"]:
                    when = T("整天")
                else:
                    begins = event["begins"].strftime("%H:%M") if event["begins"].date() == day else "…"
                    ends = event["ends"].strftime("%H:%M") if event["ends"].date() == day else "…"
                    when = f"{begins} – {ends}"
                draw.text((left + 28, y0 + 8), when, font=mid, fill=colour)
                draw.text((left + 200, y0 + 6), self._fit(event["title"], self.font(28), right - left - 220), font=self.font(28), fill=INK)
                if event["location"]:
                    draw.text((left + 200, y0 + 44), self._fit(event["location"], small, right - left - 220), font=small, fill=DIM)
            more = len(events) - view["top"] - room
            footer = T(f"還有 {more} 個,按 ↓") if more > 0 else ""
        if footer:
            draw.text((left, H - 70), self._fit(footer, small, right - left), font=small, fill=INK)
        hint = T("←→ 換日   ↑↓ 換週   X 月/週/日   A 看這一天   B 關閉" if view["view"] != "day"
                 else "←→ 換日   ↑↓ 捲動   X 月/週/日   A 請NIKI重新讀取   B 關閉")
        draw.text((left, H - 44), self._fit(hint, tiny, right - left), font=tiny, fill=DIM)

    def _open_board(self) -> None:
        """The blackboard: the owner's goals in Muse and what Niki is tracking for them.
        Read here; added, changed and ticked off by telling Niki."""
        items = self.hooks.board_items()
        updating = self.hooks.organizing("board")
        if not items and not self.hooks.board_synced():
            if not updating:
                self.hooks.board_sync()
            self.say("Niki", "黑板還是空的,我現在去把你的目標抄上來,好了會跟你說。")
            return
        ranked = sorted(items, key=lambda i: (i["kind"] != "goal", i["status"] != "active"))
        entries = [(("✓ " if i["status"] == "completed" else "● " if i["kind"] == "goal" else "○ ")
                    + i["title"][:22], ("item", i)) for i in ranked]
        entries += [("請NIKI新增或修改目標", ("change", None)),
                    ("NIKI更新中…" if updating else "請NIKI更新黑板", ("sync", None)), ("離開", ("leave", None))]

        def chosen(index) -> None:
            if index is None:
                return
            kind, what = entries[index][1]
            if kind == "item":
                self._open_goal(what)
            elif kind == "change":
                self.hooks.listen_now("goal")       # listening at once: say what to add or change, then A
            elif kind == "sync":
                if updating:
                    self.say("Niki", f"我正在抄目標:{stage_label(updating)}。")
                else:
                    self.hooks.board_sync()
                    self.say("Niki", "好,我去把目標重新抄一遍。")

        goals = sum(i["kind"] == "goal" for i in items)
        self.open_menu(f"黑板:目標 {goals} 個,追蹤中 {len(items) - goals} 件", [label for label, _ in entries], chosen)

    def _open_goal(self, goal: dict) -> None:
        kind = "目標" if goal["kind"] == "goal" else "NIKI 追蹤中的工作"
        done = "(已完成)" if goal["status"] == "completed" else ""
        actions = [("看內容", "read"), ("請NIKI修改這一項", "change"), ("返回", "back")]

        def chosen(index) -> None:
            action = actions[index][1] if index is not None else "back"
            if action == "read":
                self.say("黑板", f"【{goal['title']}】{kind}{done}\n"
                         + (f"現況:{goal['state']}\n" if goal["state"] else "") + (goal["detail"] or "(沒有說明)"))
            elif action == "change":
                self.hooks.listen_now("goal", goal)  # listening at once: say what to change, then A
            else:
                self._open_board()

        self.open_menu(f"{goal['title']}"[:26], [label for label, _ in actions], chosen)

    def _open_jukebox(self) -> None:
        """SomaFM's channels, the most listened to first."""
        channels = self.hooks.jukebox_channels()

        def chosen(index) -> None:
            if index is not None and index < len(channels):
                self.hooks.jukebox_play(channels[index])
                self.say("Niki", f"♪ 播放 {channels[index]['title']}。")

        self.open_menu("點唱機:SomaFM", [f"{c['title']}" + (f"  {c['genre'].split('|')[0]}" if c["genre"] else "")
                                       for c in channels] + ["離開"], chosen)

    # -- Documents (the filing cabinet and the desk's computer) ------------------

    def _open_documents(self, where: str) -> None:
        """The list of documents. The cabinet can also take a new one by voice;
        the computer lists what is waiting for Niki first."""
        documents = self.hooks.documents()
        if where == "computer":
            order = {"working": 0, "todo": 1, "failed": 2, "done": 3}
            documents = sorted(documents, key=lambda d: order.get(d["status"], 9))
        if where == "cabinet":
            self._open_cabinet()
            return
        self._open_desk([d for d in documents if not d.get("filed")])

    def _open_desk(self, documents: list) -> None:
        """The desk's computer: the tasks in hand (given, being done, done and not yet
        filed), a new one by voice, and filing what is finished into the cabinet."""
        finished = [d for d in documents if d["status"] in ("done", "failed")]
        entries = [(f"{DOC_MARK.get(d['status'], '?')} {d['title']}", ("folder", d)) for d in documents]
        entries.append(("＋ 請NIKI做新任務", ("new", None)))
        if finished:
            entries.append((f"把做完的 {len(finished)} 件歸檔", ("file", None)))
        entries.append(("離開", ("leave", None)))

        def chosen(index) -> None:
            if index is None:
                return
            kind, what = entries[index][1]
            if kind == "folder":
                self._open_document(what, "computer")
            elif kind == "new":
                self.hooks.listen_now("task")       # listening at once: say the task, then A
            elif kind == "file":
                self.hooks.file_documents([d["id"] for d in finished])
                self.say("Niki", f"好,這 {len(finished)} 件我收進我那邊的檔案裡,檔案櫃等一下就會看到。")

        self.open_menu("電腦:手上的工作", [label for label, _ in entries], chosen)

    def show_documents(self, title: str, documents: list, where: str = "cabinet") -> None:
        """A list of folders to open one from (also what Muse's brick.doc_show brings up)."""
        def chosen(index) -> None:
            if index is not None and index < len(documents):
                self._open_document(documents[index], where)

        self.pages, self.entries = [], []
        self.open_menu(title, [f"{DOC_MARK.get(d['status'], '?')} {d['title']}" for d in documents] + ["離開"],
                       chosen)

    def _open_cabinet(self) -> None:
        """The filing cabinet: a catalogue of the files Niki keeps on Muse's side, one
        drawer per folder there. The files stay with Muse; here they are found, their
        summaries read, and Niki asked to tidy them or to show one in full."""
        items = self.hooks.cabinet_items()
        if not items and not self.hooks.cabinet_synced():
            if not self.hooks.organizing("sync"):
                self.hooks.cabinet_sync()
            self.say("Niki", "檔案櫃還沒跟我那邊的檔案對過,我現在去對,好了會跟你說。")
            return
        groups: dict = {}
        for item in items:
            groups.setdefault(item["group"], []).append(item)
        aside = ("空間", "Google 文件", "未分類")      # not folders on Muse's side: after the real ones
        names = sorted(groups, key=lambda n: (aside.index(n) + 1 if n in aside else 0, n))
        out = self._projects_out()
        entries = [(f"【{name}】" + ("工作中" if name in out else f"{len(groups[name])} 件"), ("group", name))
                   for name in names]
        tidying, syncing = self.hooks.organizing("sort"), self.hooks.organizing("sync")
        entries += [("請NIKI搜尋檔案", ("find", None)),
                    ("NIKI整理中…" if tidying else "請NIKI整理檔案", ("tidy", None)),
                    ("NIKI同步中…" if syncing else "請NIKI重新同步", ("sync", None)), ("離開", ("leave", None))]

        def chosen(index) -> None:
            if index is None:
                return
            kind, what = entries[index][1]
            if kind == "group":
                self._open_project(what, groups[what], what not in aside)
            elif kind == "item":
                self._open_cabinet_item(what)
            elif kind == "find":
                self.hooks.listen_now("find")
            elif kind == "tidy":
                if tidying:
                    self.say("Niki", f"我正在整理:{stage_label(tidying)}。")
                elif len(items) < 2:
                    self.say("Niki", "檔案還不多,不用整理。")
                else:
                    self.hooks.organize()
                    self.say("Niki", "好,我去把我那邊的檔案整理成專案,弄完檔案櫃會跟著更新。")
            elif kind == "sync":
                if syncing:
                    self.say("Niki", f"我正在對檔案:{stage_label(syncing)}。")
                else:
                    self.hooks.cabinet_sync()
                    self.say("Niki", "好,我去對一下我那邊的檔案。")

        self.open_menu(f"檔案櫃({len(items)} 件)", [label for label, _ in entries], chosen)

    def _projects_out(self) -> dict:
        """The projects taken out of the cabinet: on a desk, not yet filed back."""
        return {d["project"]: d for d in self.hooks.documents() if d.get("project") and not d.get("filed")}

    def _cabinet_label(self, item: dict) -> str:
        kinds = {"doc": "文件", "sheet": "試算表", "slide": "簡報", "space": "空間", "note": "筆記", "link": "連結"}
        return f"{item['title']}  {kinds.get(item['kind'], '文件')}"

    PROJECT_PARTS = {"summary.md": "摘要", "quest.md": "任務", "research.md": "研究", "log.md": "紀錄"}

    def _open_project(self, name: str, items: list, is_project: bool, back=None) -> None:
        """One drawer: a project folder on Muse's side. Its four notes first (summary,
        quest, research, log), then what is in Result/; and the way to send the whole
        project back to a desk to be changed, by saying what to change."""
        parts = list(self.PROJECT_PARTS)

        def part(item) -> str:
            return item["key"].rsplit("/", 1)[-1].lower()

        def rank(item) -> tuple:
            return (parts.index(part(item)) if part(item) in parts else len(parts), item["key"])

        items = sorted(items, key=rank)
        entries = []
        for item in items:
            label = self.PROJECT_PARTS.get(part(item))
            if label is None:
                label = ("成果:" if "/result/" in item["key"].lower() else "") + self._cabinet_label(item)
            else:                                   # "quest.md" says little as a heading
                item = dict(item, title=f"{name}:{label}")
            entries.append((label, ("item", item)))
        at_desk = self._projects_out().get(name)
        if is_project and back is None:
            entries.append((f"工作中:打開「{at_desk['title']}」" if at_desk else "請NIKI再次修改", ("rework", None)))
        entries.append(("返回", ("back", None)))

        def chosen(index) -> None:
            kind, what = entries[index][1] if index is not None else ("back", None)
            if kind == "item":
                self._open_cabinet_item(what)
            elif kind == "rework":
                if at_desk:                         # it is out: straight to the task that has it
                    current = next((d for d in self.hooks.documents() if d["id"] == at_desk["id"]), at_desk)
                    self._open_document(current, "computer")
                else:
                    self.hooks.listen_now("rework", name)   # listening at once: say what to change, then A
            else:
                (back or self._open_cabinet)()

        self.pages, self.entries = [], []
        self.open_menu((f"專案:{name}" + ("(工作中)" if at_desk else "")) if is_project else f"檔案櫃:{name}", [label for label, _ in entries], chosen)

    def show_cabinet_items(self, title: str, items: list) -> None:
        """Some of the cabinet's files to open one from (also what Muse's brick.cabinet show brings up)."""
        def chosen(index) -> None:
            if index is not None and index < len(items):
                self._open_cabinet_item(items[index])

        self.pages, self.entries = [], []
        self.open_menu(title, [self._cabinet_label(item) for item in items] + ["離開"], chosen)

    def _open_cabinet_item(self, item: dict) -> None:
        """One file in the cabinet: its summary here, the whole of it from Niki or in the Muse app."""
        if item["key"].lower().endswith(".md"):     # a note: its text is already here, so it opens at once
            text = self.hooks.cabinet_text(item)
            if text:
                self.show_document(text, item["title"])
            else:
                self.say("檔案", f"【{item['title']}】\n{item['summary'] or '這份筆記還是空的。'}")
            return
        # The real file, read on the Brick itself. Asking Muse to send its words took a
        # whole round trip of hers while the owner waited; the browser opens the thing
        # as it actually is, and the Brick is free in the meantime.
        actions = [("用瀏覽器開", "browser")] if item.get("url") else []
        actions.append(("看摘要", "summary"))
        actions.append(("用手機開(QR 碼)", "open") if item.get("url") else ("要在哪裡開?", "where"))
        actions.append(("返回", "back"))

        def chosen(index) -> None:
            action = actions[index][1] if index is not None else "back"
            if action == "summary":
                self.say("檔案", f"【{item['title']}】\n{item['summary'] or '這份檔案還沒有摘要。'}")
            elif action == "browser":
                self._browse(item["url"])
            elif action == "open":
                self.hooks.open_output({"title": item["title"], "url": item["url"]})
            elif action == "where":
                if item["kind"] == "space":
                    place = "Library 的空間(Spaces)"
                elif "your_files/" in item["key"]:
                    place = f"Library 的 System files,「{item['group']}」資料夾"
                else:
                    place = "Google 雲端硬碟"
                self.say("Niki", f"「{item['title']}」放在我這邊,要看原檔請開手機的 Muse App:{place}。")
            else:
                self._open_cabinet()

        self.open_menu(item["title"], [label for label, _ in actions], chosen)

    def _open_document(self, document: dict, where: str) -> None:
        """One task folder: its brief, what Niki made, and what to do with it."""
        status = document["status"]
        outputs = document.get("outputs") or []
        actions = [("任務說明", "read")]
        if status == "working":
            actions.append(("請NIKI追加工作", "add"))
        if outputs:
            actions.append((f"成果({len(outputs)})", "outputs"))
        if document.get("result"):
            actions.append(("結果摘要", "result"))
        files = [i for i in self.hooks.cabinet_items() if document.get("project") and i["group"] == document["project"]]
        if files and status != "todo":
            actions.append((f"專案檔案({len(files)})", "project"))
        if status in ("done", "failed"):
            actions.append(("請NIKI重新修改", "redo"))
        if status in ("done", "failed") and not document.get("filed"):
            actions.append(("歸檔到檔案櫃", "file"))
        if status != "working":
            actions.append(("請NIKI處理" if status == "todo" else "請NIKI從頭重做", "run"))
            actions.append(("刪除", "delete"))
        actions.append(("返回", "back"))

        def chosen(index) -> None:
            action = actions[index][1] if index is not None else "back"
            if action == "read":
                project = f"\n專案:{document['project']}" if document.get("project") else ""
                self.say("工作", f"【{document['title']}】({DOC_STATUS.get(status, status)}){project}\n{document['body']}")
            elif action == "project":
                self._open_project(document["project"], files, True,
                                   back=lambda: self._open_document(document, where))
            elif action == "redo":
                self.hooks.listen_now("redo", document["id"])  # listening at once: say what to change, then A
            elif action == "add":
                self.hooks.listen_now("add", document["id"])   # listening at once: say it, then A
            elif action == "result":
                self.say("Niki", f"【{document['title']}】\n{document['result']}")
            elif action == "outputs":
                self._open_outputs(document, where)
            elif action == "run":
                self.hooks.run_document(document["id"])
                self.say("Niki", f"好,「{document['title']}」我在背景處理,做完會通知你。"
                         + ("它先回到辦公桌上。" if document.get("filed") else ""))
            elif action == "file":
                self.hooks.file_documents([document["id"]])
                self.say("Niki", f"好,「{document['title']}」我收進我那邊的檔案裡,檔案櫃等一下就會看到。")
            elif action == "delete":
                self.hooks.delete_document(document["id"])
                self._open_documents(where)
            else:
                self._open_documents(where)

        self.open_menu(f"{document['title']}:{DOC_STATUS.get(status, status)}", [label for label, _ in actions], chosen)

    def _open_outputs(self, document: dict, where: str) -> None:
        outputs = document.get("outputs") or []
        kinds = {"gdoc": "文件", "gsheet": "試算表", "gslide": "簡報", "link": "連結", "file": "檔案"}

        def chosen(index) -> None:
            if index is None or index >= len(outputs):
                self._open_document(document, where)
            else:
                self._open_output(outputs[index], lambda: self._open_outputs(document, where))

        self.open_menu("成果", [f"{kinds.get(o.get('kind'), '成果')}:{o['title']}" for o in outputs] + ["返回"], chosen)

    def _browse(self, url: str) -> None:
        """Hand the screen to the browser. It takes the whole display — this screen
        cannot hold a window of it — so the Muse screen closes and comes back when
        the browser is quit."""
        if not self.hooks.browse(url):
            self.say("系統", "這台機器上還沒裝瀏覽器。")       # say() puts it in the owner's language

    def _open_output(self, output: dict, back) -> None:
        """One thing Niki made: read it here, or take it to the phone."""
        picture = str(output.get("path") or "").lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
        where = output.get("url") or (f"file://{output['path']}" if output.get("path") else "")
        actions = [("在這裡打開", "open")] if picture else []
        if where and not picture:
            actions.append(("用瀏覽器開", "browser"))
        if output.get("url"):
            actions.append(("用手機開(QR 碼)", "open"))
        actions.append(("返回", "back"))

        def chosen(index) -> None:
            action = actions[index][1] if index is not None else "back"
            if action == "open":
                self.hooks.open_output(output)
            elif action == "browser":
                self._browse(where)
            else:
                back()

        self.open_menu(output["title"], [label for label, _ in actions], chosen)

    # -- Time -----------------------------------------------------------------

    def describe(self) -> dict:
        """What is going on in the office, for Muse (brick.status, and the note
        sent along with the owner's messages)."""
        near = self.facing_station()
        if near is None:                            # beside something, though not facing it
            near = next((self.station_at[(self.x + dx, self.y + dy)] for dx, dy in DIRS.values()
                         if (self.x + dx, self.y + dy) in self.station_at), None)
        if near is not None and near.get("kind") == "helper":
            at, at_name = "helper", f"正在{near['helper']['title']}的分身"
        elif near is not None and near.get("kind") == "worker":
            task = near.get("worker") or near.get("parked")
            at, at_name = "task_desk", f"「{task['title']}」的工作桌" if task else "空的工作桌"
        else:
            at, at_name = (near["id"], near["name"]) if near else (None, "")
        call = self.hooks.call_state()
        showing = ("call" if call != "idle" else "question" if self.hooks.current_ask()
                   else f"menu: {self.menu['title']}" if self.menu else "picture" if self.image is not None
                   else "reading (full screen)" if self.pages and self.full
                   else "message" if self.pages
                   else "playing 2048 (a window over the room)" if self.game
                   else ("a document (full screen)" if self.viewer.doc is not None else "a picture (full screen)")
                   if self.viewer is not None else "room")
        idle = self.clock - self.last_input
        return {"niki": {"x": self.x, "y": self.y, "facing": self.facing, "at": at, "at_name": at_name,
                         "moved_by": ("you" if self.route and self.sent_by_muse
                                      else "herself (idle stroll)" if self.route or idle >= IDLE_AFTER_S
                                      else "owner")},
                "showing": showing, "owner_idle_s": int(idle)}

    # -- Niki moving by herself (Muse's brick.niki, and idle strolls) -----------

    def send_niki(self, station_id, emote: str = "") -> None:
        """From another thread: Muse sends Niki to a piece of furniture, shows an emote, or both."""
        self.goal = (station_id, emote)

    def _path_to(self, wanted: set) -> list:
        """The shortest walk from Niki's tile to any tile of `wanted` (breadth first)."""
        start = (self.x, self.y)
        came, queue = {start: None}, [start]
        while queue:
            tile = queue.pop(0)
            if tile in wanted:
                path = []
                while tile != start:
                    path.append(tile)
                    tile = came[tile]
                return path[::-1]
            for dx, dy in DIRS.values():
                step = (tile[0] + dx, tile[1] + dy)
                if (step not in came and 0 <= step[0] < COLS and 1 <= step[1] < ROWS
                        and step not in self.blocked):
                    came[step] = tile
                    queue.append(step)
        return []

    def _head_for(self, station_id, emote: str) -> bool:
        """Start walking to the nearest free tile next to a station; False if there is none."""
        station = next((s for s in self.office["stations"] if s["id"] == station_id), None)
        if station is None:
            return False
        tiles = {tuple(t) for t in station["tiles"]}
        beside = {}                                 # free tile -> the way to face from it
        for tx, ty in tiles:
            for facing, (dx, dy) in DIRS.items():
                beside.setdefault((tx - dx, ty - dy), facing)
        wanted = {t for t in beside if t not in self.blocked and 0 <= t[0] < COLS and 1 <= t[1] < ROWS}
        if (self.x, self.y) in wanted:
            self.route, self.facing = [], beside[(self.x, self.y)]
            self._show_emote(emote)
            return True
        path = self._path_to(wanted)
        if not path:
            return False
        self.route, self.route_end = path, (beside[path[-1]], emote)
        return True

    def _show_emote(self, emote: str) -> None:
        if emote:
            self.emote_text, self.emote_until = emote[:2], self.clock + 4.0

    def _self_move(self, held, busy: bool) -> None:
        """Niki walking without the d-pad: where Muse sent her, or a stroll when
        nobody has touched the Brick for a while. Any direction pressed takes over."""
        if held:
            self.route, self.goal, self.last_input = [], None, self.clock
            return
        if self.goal is not None:
            (station_id, emote), self.goal = self.goal, None
            self.sent_by_muse = True
            self.next_stroll = self.clock + IDLE_AFTER_S
            if station_id is None or not self._head_for(station_id, emote):
                self._show_emote(emote)
        elif (not self.route and not busy and self.clock - self.last_input >= IDLE_AFTER_S
              and self.clock >= self.next_stroll and self.hooks.call_state() == "idle"):
            import random
            self.sent_by_muse = False
            self.next_stroll = self.clock + random.uniform(6, 16)
            if random.random() < 0.6:
                station = random.choice(self.office["stations"])
                self._head_for(station["id"], IDLE_EMOTES.get(station["kind"], ""))
            else:
                spot = (random.randrange(COLS), random.randrange(1, ROWS))
                if spot not in self.blocked:
                    self.route, self.route_end = self._path_to({spot}), None
        if self.route and self.move_from is None and not busy and self.mood != "listening":
            step = self.route.pop(0)
            if step in self.blocked:                # a desk appeared on the way
                self.route = []
                return
            self.facing = next(f for f, (dx, dy) in DIRS.items() if (self.x + dx, self.y + dy) == step)
            self.move_from, self.move_t = (self.x, self.y), 0.0
            self.x, self.y = step
            if not self.route and self.route_end:
                self._arrival, self.route_end = self.route_end, None

    def _seat_workers(self) -> None:
        """Take the running background work from brickd. Tasks sit at desks; Niki's
        helpers (tidying the cabinet, sorting the mail) stand by their furniture, each
        on a free tile of its own. When who is there changes, the room is rearranged."""
        self.workers = [w for w in self.hooks.workers() if w["slot"] < len(WORKER_DESKS)]
        self.helpers = self.hooks.helpers()
        running, parked = {w["slot"]: w for w in self.workers}, self.hooks.desks()
        for slot, station in self.desk_stations.items():
            station["worker"] = running.get(slot)
            station["parked"] = None if slot in running else parked.get(slot)
        present = (tuple(sorted(running)), tuple(h["key"] for h in self.helpers))
        if present == self.worker_slots:
            for helper in self.helpers:         # the stage, or a question, may have changed
                tile = self.helper_tiles.get(helper["key"])
                if tile in self.station_at:
                    self.station_at[tile]["helper"] = helper
            return
        self.worker_slots = present
        self.blocked, self.station_at = set(self.base_blocked), dict(self.base_station_at)
        for slot in running:                                # a clone at work takes her seat
            seat = WORKER_DESKS[slot][1]
            self.blocked.add(seat)
            self.station_at[seat] = self.desk_stations[slot]
        self.helper_tiles = {key: tile for key, tile in self.helper_tiles.items()
                             if key in present[1] and tile not in self.blocked}
        for helper in self.helpers:
            tile = self.helper_tiles.get(helper["key"]) or self._free_tile_by(helper["kind"])
            if tile is None:
                continue                                    # nowhere to stand: she works unseen
            self.helper_tiles[helper["key"]] = tile
            self.blocked.add(tile)
            self.station_at[tile] = {"kind": "helper", "helper": helper}
        if (self.x, self.y) in self.blocked:                # a desk appeared where Niki stood
            self.x, self.y = self.office.get("start", [8, 3])
            self.move_from = None
        self.route = []
        self.background = self._draw_room()
        self._dirty_all = True

    def _free_tile_by(self, kind: str):
        taken = set(self.blocked) | {(self.x, self.y)} | ({self.move_from} if self.move_from else set())
        return free_tile_by(self.office, kind, taken)

    @staticmethod
    def _worker_tiles(slot: int) -> list:
        (dx, dy), seat = WORKER_DESKS[slot]
        return [(dx, dy), (dx + 1, dy), (dx + 2, dy), seat]

    def tick(self, dt: float, held: str | None) -> list:
        """Advance by `dt` seconds with direction `held`; return the changed boxes."""
        self.clock += dt
        self._seat_workers()
        if self._passing() and not self.menu:
            if not self._typing_done():
                self._read_since = None
            elif getattr(self, "_read_since", None) is None:
                self._read_since = self.clock
            elif held or self.clock - self._read_since > 2.0 + 0.07 * self._page_length():
                self._read_since = None
                self._next_entry()              # read: no need to press A
        busy = bool(self.menu or (self.pages and not self._passing()) or self.image or self.hooks.current_ask()
                    or self.calendar or self.pairing or self.game or self.viewer or self.viewer_loading)
        if not self.pairing and not getattr(self, "_asked_to_pair", False) and self.clock > 1.0:
            self._asked_to_pair = True
            if not self.hooks.paired():             # nothing works until it is paired: show how, first thing
                self._open_pairing(start=False)
        if self.b_held_since is not None and self.clock - self.b_held_since >= HOLD_TO_LEAVE_S:
            self.leave = True
        if self.move_from is not None:
            self.move_t += dt / STEP_S
            if self.move_t >= 1.0:
                self.move_from, self.move_t = None, 0.0
                arrival, self._arrival = getattr(self, "_arrival", None), None
                if arrival:                         # she is there: turn to it
                    self.facing = arrival[0]
                    self._show_emote(arrival[1])
        if self.viewer_loading is not None and self._loading_drawn:
            self._load_viewer()                         # the notice is on the screen: now read it in
        if self.viewer is not None and not self.menu and not self.pages:
            self._viewer_tick(dt, held)
        self._self_move(held, busy)
        if self.move_from is None and held and not busy and self.mood != "listening":
            self.facing = held
            dx, dy = DIRS[held]
            target = (self.x + dx, self.y + dy)
            if 0 <= target[0] < COLS and 1 <= target[1] < ROWS and target not in self.blocked:
                self.move_from, self.move_t = (self.x, self.y), 0.0
                self.x, self.y = target
        if self.pages and self.full:
            self.typed = float(self._page_length())     # a full page is shown at once
        elif self.pages and not self._typing_done():
            self.typed = min(self._page_length(), self.typed + dt * TYPE_CPS)
        return self._redraw()

    # -- Drawing --------------------------------------------------------------

    def _sprite_xy(self) -> tuple:
        if self.move_from is None:
            return self.x * TILE, self.y * TILE
        fx, fy = self.move_from
        t = self.move_t
        return round((fx + (self.x - fx) * t) * TILE), round((fy + (self.y - fy) * t) * TILE)

    def _redraw(self) -> list:
        """Bring `self.frame` up to date; return the boxes that changed."""
        if self.pairing and not self.pages and not self.menu:
            view = self.hooks.pairing_view()
            signature = ("full", "pairing", tuple(sorted(view.items())), self.hooks.paired())
            if signature == self._last_signature and not self._dirty_all:
                return []
            self._last_signature, self._dirty_all = signature, False
            self._draw_pairing(view)
            return [(0, 0, W, H)]
        if self.calendar and not self.pages and not self.menu:
            view = self.calendar
            signature = ("full", "calendar", view["view"], view["day"], view["top"], self.hooks.calendar_synced(),
                         bool(self.hooks.organizing("cal")), int(self.clock / 30))
            if signature == self._last_signature and not self._dirty_all:
                return []
            self._last_signature, self._dirty_all = signature, False
            self._draw_calendar()
            return [(0, 0, W, H)]
        if self.viewer_loading is not None:
            if self._loading_drawn and not self._dirty_all:
                return []
            self._dirty_all, self._last_signature = False, ("full", "loading")
            viewer.draw_loading(self.frame, self.font)
            self._loading_drawn = True
            return [(0, 0, W, H)]
        if self.viewer is not None and not self.pages and not self.menu and self.hooks.current_ask() is None:
            signature = ("full", "viewer") + self.viewer.signature(self.clock)
            if signature == self._last_signature and not self._dirty_all:
                return []
            self._last_signature, self._dirty_all = signature, False
            return viewer.draw(self.frame, self.viewer, self.font, self.clock)
        if self.game and not self.pages and not self.menu and self.hooks.current_ask() is None:
            view = self.game
            if view["backdrop"] is None:                # the room as it is now, once, behind the window
                self.game, self._dirty_all, self._last_signature = None, True, None
                self._redraw()
                self.game = view
                view["backdrop"] = floating_2048.backdrop(self.frame)
                self._dirty_all = True
            since = None if view["moved_at"] is None else self.clock - view["moved_at"]
            if since is not None and since >= floating_2048.MOVE_S:
                since = view["moved_at"] = None         # the move has been shown: one last frame, at rest
            signature = ("full", "game") + view["game"].signature()
            if since is None and signature == self._last_signature and not self._dirty_all:
                return []
            if self._dirty_all:
                view["base"] = None                     # the whole screen again, not just the board
            self._last_signature, self._dirty_all = (signature if since is None else ("full", "game", "moving")), False
            return floating_2048.draw(self.frame, view["game"], self.font, view, since)
        if self.game:
            self.game["backdrop"] = self.game["base"] = None               # something else is on the screen: the room is drawn again
        if self.full and self.pages:
            signature = ("full", self.speaker, self.page, len(self.pages))
            if signature == self._last_signature and not self._dirty_all:
                return []
            self._last_signature, self._dirty_all = signature, False
            self._draw_reader()
            return [(0, 0, W, H)]
        if self._last_signature and self._last_signature[0] == "full":
            self._last_signature, self._dirty_all = None, True
        dirty = []
        call = self.hooks.call_state()
        ask = self.hooks.current_ask()
        overlay = (self.menu and (self.menu["title"], tuple(self.menu["options"]), self.menu["index"]),
                   ask and (ask["question"], tuple(ask["options"]), ask.get("index", 0)),
                   id(self.image) if self.image is not None else None)
        station = self.facing_station() if self.move_from is None else None
        emote = self._emote(call)
        talking = call == "speaking" or (self.pages and not self._typing_done())
        sx, sy = self._sprite_xy()
        # While she listens (a menu item that takes speech, or Y held) the big Niki
        # comes forward as in a call, so it is plain that now is the time to speak.
        if call == "idle" and self.mood == "listening":
            call = "expecting"
        in_call = call != "idle"
        was_call = bool(self._last_signature and self._last_signature[1] and self._last_signature[1][0] == "call")
        if was_call and not in_call:
            self._dirty_all = True
        face = self._face(call) if in_call else None
        sprite_state = ("call", call) + face if in_call else (sx, sy, self.facing, int(self.clock * 6) % 2 if (self.move_from or talking) else 0,
                        emote, talking, self.hooks.unread() > 0, self.hooks.busy_text() != "")
        music = self.hooks.jukebox_state()
        self._music = music if music.get("playing") else None
        self._tv_behind = self.hooks.tv_background()
        self._tv_loading = self.hooks.tv_loading()
        box_state = (self.speaker, self.page, int(self.typed), len(self.pages), len(self.entries), call,
                     self.mood, self.hooks.busy_text(),
                     station and (station.get("name") or repr((station.get("worker"), station.get("parked"),
                                                                  station.get("helper")))),
                     int(self.clock * 2) % 2 if self.pages and self._typing_done() else 0,
                     int(self.clock) if call != "idle" else 0, ask is not None,
                     None if self.b_held_since is None else int((self.clock - self.b_held_since) * 5),
                     (music.get("title"), music.get("now"), music.get("playing")), self._tv_behind,
                     self._tv_loading)
        workers_state = (tuple((w["slot"], w["stage"][:40]) for w in self.workers),
                         int(self.clock * 4) % 24 if (self._tv_behind or self.helpers
                                                       or any(w.get("asking") for w in self.workers))
                         else int(self.clock * 1.5) % 2 if self.workers or self._music else 0,
                         bool(self._music), bool(self._tv_behind) and id(self.hooks.tv_preview()),
                         tuple((h["key"], h["stage"][:40], h["asking"]) for h in self.helpers),
                         tuple(w.get("asking") for w in self.workers),
                         tuple((slot, st["parked"] and st["parked"]["id"]) for slot, st in self.desk_stations.items()),
                         self._wall_state())
        signature = (overlay, sprite_state, box_state, workers_state)
        if signature == self._last_signature and not self._dirty_all:
            return dirty
        previous = self._last_signature or (None, None, None, None)
        self._last_signature = signature

        if in_call:
            # A call: Niki fills the middle of the room, and the room waits behind her.
            whole = (self._dirty_all or not was_call or overlay != previous[0]
                     or overlay != (None, None, None))
            if whole or sprite_state != previous[1]:
                area = (0, 0, W, MAP_H) if whole else PORTRAIT_BOX
                self.frame.paste(self._backdrop().crop(area), area[:2])
                draw_portrait(ImageDraw.Draw(self.frame), *face)
                if whole:
                    self._draw_overlays(ask)
                dirty.append(area)
                self._last_sprite_box = None
        elif (self._dirty_all or overlay != previous[0] or (overlay != (None, None, None))
                or workers_state != previous[3]):
            map_changed = (self._dirty_all or overlay != previous[0] or sprite_state != previous[1]
                           or workers_state != previous[3])
            if map_changed:
                self.frame.paste(self.background.crop((0, 0, W, MAP_H)), (0, 0))
                self._draw_dynamic(sx, sy, sprite_state)
                self._draw_overlays(ask)
                dirty.append((0, 0, W, MAP_H))
                self._last_sprite_box = None
        elif sprite_state != previous[1]:
            # Only Niki changed: restore and redraw the tiles she touches.
            box = (max(0, sx - TILE), max(0, sy - TILE - 8), min(W, sx + 2 * TILE), min(MAP_H, sy + TILE + 8))
            old = self._last_sprite_box or box
            area = (min(box[0], old[0]), min(box[1], old[1]), max(box[2], old[2]), max(box[3], old[3]))
            self.frame.paste(self.background.crop(area), area[:2])
            self._draw_dynamic(sx, sy, sprite_state)
            self._last_sprite_box = box
            dirty.append(area)
        if self._dirty_all or box_state != previous[2]:
            self._draw_box(call, station, ask)
            dirty.append(BOX)
        self._dirty_all = False
        return dirty

    def _backdrop(self) -> Image.Image:
        """The room dimmed, with a soft light where Niki stands during a call."""
        if self._call_backdrop is None or self._call_backdrop[0] is not self.background:
            room = self.background.crop((0, 0, W, MAP_H)).point(lambda v: v * 2 // 5)
            draw = ImageDraw.Draw(room)
            cx, cy = W // 2, MAP_H // 2 + 6
            for radius, shade in ((246, (70, 66, 110)), (232, (112, 104, 170)), (218, (226, 222, 246))):
                draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=shade)
            self._call_backdrop = (self.background, room)
        return self._call_backdrop[1]

    def _face(self, call: str) -> tuple:
        """Niki's face for this moment of a call: (mouth 0-3, eyes, lift, call).
        Her mouth follows her voice; she nods along while the owner talks."""
        out, mic = self.hooks.call_levels()
        self._mouth += (out - self._mouth) * (0.7 if out > self._mouth else 0.45)
        self._nod += (mic - self._nod) * 0.25
        blink = (self.clock % 3.7) < 0.13 or 1.9 < (self.clock % 7.3) < 2.02
        if call == "connecting":
            return 0, "closed", int(self.clock * 2) % 2, call
        if call == "expecting":             # all ears: wide eyes, a little open smile, leaning in
            return 1, "closed" if blink else "wide", int(self.clock * 2.5) % 2, call
        if call == "speaking":
            level = self._mouth
            mouth = 3 if level > 0.30 else 2 if level > 0.10 else 1 if level > 0.02 else 0
            eyes = "closed" if blink else "happy" if level > 0.42 else "open"
            return mouth, eyes, 1 if level > 0.10 else 0, call
        nodding = self._nod > 0.05
        return 0, "closed" if blink else "open", (int(self.clock * 3) % 2 if nodding else 0), call

    def invalidate(self) -> None:
        self._dirty_all = True

    def _emote(self, call: str) -> str:
        if self.mood == "listening" or call == "listening":
            return "♪"
        if self.mood == "thinking" or self.hooks.busy_text() or call == "connecting":
            return "…"
        if self.hooks.unread() > 0 or self.entries:
            return "!"
        if self.clock < self.emote_until:
            return self.emote_text
        return ""

    def _bubble(self, draw, nx: int, ny: int, text: str) -> None:
        """A small label over the character standing on the tile at (nx, ny)."""
        if not text:
            return
        text = T(text)
        font = self.font(20)
        while len(text) > 2 and font.getlength(text) > STAGE_WIDTH:
            text = text[:-2] + "…"
        wide = max(30, int(font.getlength(text)) + 20)
        left = min(max(4, nx + TILE // 2 - wide // 2), W - wide - 4)
        top = max(2, ny - 26)
        draw.rounded_rectangle((left, top, left + wide, top + 28), radius=9, fill=PAPER, outline=INK, width=2)
        draw.text((left + wide / 2 - font.getlength(text) / 2, top + 1), text, font=font, fill=INK)

    def _draw_tv_screen(self, draw, station: dict, step: int) -> None:
        """The office TV showing what plays behind: the video's thumbnail, with a
        band of light moving down it so it looks alive; moving colours without one."""
        (tx, ty), tiles = station["tiles"][0], len(station["tiles"])
        left, top = tx * TILE + 4 * P, ty * TILE + 3 * P
        width, height = (tiles * 16 - 8) * P, 8 * P
        picture = self.hooks.tv_preview()
        if picture is not None:
            cached = getattr(self, "_tv_thumb", None)
            if cached is None or cached[0] is not picture:
                small = picture.resize((width, max(height, width * picture.height // picture.width)))
                crop_top = (small.height - height) // 2
                cached = self._tv_thumb = (picture, small.crop((0, crop_top, width, crop_top + height)))
            self.frame.paste(cached[1], (left, top))
        else:
            colours = ((90, 140, 220), (220, 120, 150), (120, 200, 150), (230, 190, 90))
            for band in range(4):
                draw.rectangle((left + band * width // 4, top, left + (band + 1) * width // 4 - 1, top + height - 1),
                               fill=colours[(band + step) % 4])
        glow = top + (step * 4) % (height - 4)              # a band of light running down, 4 times a second
        draw.rectangle((left, glow, left + width - 1, glow + 3), fill=(255, 255, 255))
        if step % 8 < 2:                                    # and the picture flickers now and then
            draw.rectangle((left, top, left + width - 1, top + height - 1), outline=(255, 255, 255), width=4)
        else:
            draw.rectangle((left, top, left + width - 1, top + height - 1), outline=(150, 210, 255), width=2)
        for bar in range(5):                                # sound bars beside the set
            tall = 4 + ((step * (bar + 3) + bar * 5) % 5) * 5
            x = left + width + 10 + bar * 7
            draw.rectangle((x, top + height - tall, x + 4, top + height - 1), fill=(90, 140, 220))

    def _wall_state(self) -> tuple:
        """What the wall clock and the battery show now."""
        battery = self.hooks.battery()
        return (time.strftime("%H:%M"), battery.get("percent", -1), battery.get("status") == "Charging",
                bool(battery.get("usb_power")))

    def _draw_wall_clock(self, draw) -> None:
        """The clock on the wall, top right: the time of day."""
        left, top, right, bottom = W - 122, 7, W - 14, 47
        draw.rectangle((left, top, right, bottom), fill=INK)
        draw.rectangle((left + 4, top + 4, right - 4, bottom - 4), fill=(28, 44, 40))
        font, text = self.font(26), time.strftime("%H:%M")
        box = font.getbbox(text)
        draw.text(((left + right - (box[2] - box[0])) / 2 - box[0], (top + bottom - (box[3] - box[1])) / 2 - box[1]),
                  text, font=font, fill=(140, 230, 170))

    def _draw_battery(self, draw) -> None:
        """The Brick's battery, in the bottom left corner of the room."""
        battery = self.hooks.battery()
        percent = battery.get("percent", -1)
        if not isinstance(percent, int) or percent < 0:
            return                                      # nothing to read it from
        powered = battery.get("status") == "Charging" or bool(battery.get("usb_power"))
        font, text = self.font(20), f"{min(percent, 100)}%"
        left, bottom = 8, MAP_H - 8
        right, top = left + 62 + (22 if powered else 0) + round(font.getlength(text)) + 10, bottom - 34
        draw.rounded_rectangle((left, top, right, bottom), radius=8, fill=PAPER, outline=INK, width=2)
        x, y = left + 9, top + 8                        # the cell: 40 by 18, with its cap
        draw.rectangle((x, y, x + 40, y + 18), outline=INK, width=2)
        draw.rectangle((x + 41, y + 5, x + 44, y + 13), fill=INK)
        level = (224, 60, 50) if percent <= 15 else WARN if percent <= 35 else GOOD
        draw.rectangle((x + 4, y + 4, x + 4 + round(32 * min(percent, 100) / 100), y + 14), fill=level)
        x += 52
        if powered:                                     # plugged in: a bolt
            draw.polygon(((x + 9, y - 2), (x + 1, y + 10), (x + 7, y + 10), (x + 4, y + 20), (x + 13, y + 7),
                          (x + 7, y + 7)), fill=WARN)
            x += 22
        box = font.getbbox(text)
        draw.text((x - box[0], (top + bottom - (box[3] - box[1])) / 2 - box[1]), text, font=font, fill=INK)

    def _draw_dynamic(self, sx: int, sy: int, state: tuple) -> None:
        draw = ImageDraw.Draw(self.frame)
        _, _, facing, frame, emote, talking, unread, working = state
        self._draw_wall_clock(draw)
        self._draw_battery(draw)
        # Live furniture: the mailbox flag and the desk's monitor.
        for station in self.office["stations"]:
            x, y = station["tiles"][0]
            if station["kind"] == "mailbox" and unread:
                px(draw, x * TILE, y * TILE, 11, 3, 3, 3, (224, 60, 50))
            if station["kind"] == "desk" and working:
                mx, my = station["tiles"][len(station["tiles"]) // 2]
                px(draw, mx * TILE, my * TILE, 4, 3, 8, 5, (140, 230, 170))
        beat = int(self.clock * 1.5) % 2
        fast = int(self.clock * 4)
        for helper in self.helpers:                     # a second Niki busy beside the cabinet, the mailbox...
            tile = self.helper_tiles.get(helper["key"])
            home = next((s["tiles"][0] for s in self.office["stations"] if s["kind"] == helper["kind"]), None)
            if tile is None or home is None:
                continue
            nx, ny = tile[0] * TILE, tile[1] * TILE
            toward = ("left" if tile[0] > home[0] else "right" if tile[0] < home[0]
                      else "up" if tile[1] > home[1] else "down")
            draw_niki(draw, nx, ny, toward if fast % 4 < 3 else "down", fast % 2, False,
                      CLONE_LOOKS.get(helper["kind"], CLONE_LOOKS[1]))
            if toward in ("left", "right") and tile[1] == home[1] and abs(tile[0] - home[0]) == 1:
                for sheet in range(3):                  # papers on their way to it
                    phase = (fast + sheet * 2) % 6
                    column = 1 - phase if toward == "left" else 12 + phase
                    px(draw, nx, ny, column, 3 + sheet * 3 + (phase % 2), 3, 2, PAPER)
                    px(draw, nx, ny, column, 3 + sheet * 3 + (phase % 2), 3, 1, (200, 196, 186))
            self._bubble(draw, nx, ny, "?" if helper["asking"] and fast % 4 < 3 else
                         "" if helper["asking"] else stage_label(helper["stage"]))
        for worker in self.workers:                     # a task at a desk with a question for the owner
            if worker.get("asking") and fast % 4 < 3:
                _, (wx, wy) = WORKER_DESKS[worker["slot"]]
                self._bubble(draw, wx * TILE + 40, wy * TILE - 26, "?")
        if getattr(self, "_tv_behind", ""):             # a video plays behind: the little TV is on
            for station in self.office["stations"]:
                if station["kind"] == "tv":
                    self._draw_tv_screen(draw, station, int(self.clock * 4))
        if getattr(self, "_music", None):               # the jukebox is playing: lights and notes
            for station in self.office["stations"]:
                if station["kind"] == "jukebox":
                    jx, jy = station["tiles"][0][0] * TILE, station["tiles"][0][1] * TILE
                    px(draw, jx, jy, 5, 4, 6, 2, (250, 220, 90) if beat else (240, 120, 160))
                    note = self.font(24)
                    draw.text((jx + 44 - 10 * beat, jy - 22 + 6 * beat), "♪", font=note, fill=ACCENT)
                    draw.text((jx + 8 + 6 * beat, jy - 10 - 8 * beat), "♪", font=note, fill=(204, 72, 62))
        for slot, station in self.desk_stations.items():    # a finished task lies on its desk
            if station["parked"]:
                (dx, dy), (wx, wy) = WORKER_DESKS[slot]
                done = station["parked"]["status"] == "done"
                px(draw, (dx + 1) * TILE, dy * TILE, 4, 3, 8, 5, (120, 190, 250) if done else (240, 170, 90))
                px(draw, dx * TILE, dy * TILE, 4, 4, 6, 3, PAPER)                 # the papers she left
                px(draw, dx * TILE, dy * TILE, 5, 3, 6, 1, (200, 196, 186))
                self._bubble(draw, wx * TILE, wy * TILE + 30, "完成" if done else
                             "待辦" if station["parked"]["status"] == "todo" else "×")
        for worker in self.workers:
            (dx, dy), (wx, wy) = WORKER_DESKS[worker["slot"]]
            px(draw, (dx + 1) * TILE, dy * TILE, 4, 3, 8, 5, (140, 230, 170))     # her monitor is on
            px(draw, (dx + 1) * TILE, dy * TILE, 5 + 3 * beat, 5, 3, 1, (60, 140, 90))
            draw_niki(draw, wx * TILE, wy * TILE, "down", beat, False, CLONE_LOOKS.get(worker["slot"]))
            stage = stage_label(worker["stage"])
            font = self.font(20)
            text = stage
            while len(text) > 2 and font.getlength(text) > STAGE_WIDTH:
                text = text[:-2] + "…"
            width = int(font.getlength(text)) + 20
            left = min(max(4, wx * TILE + TILE // 2 - width // 2), W - width - 4)
            top = max(2, wy * TILE - 26)
            draw.rounded_rectangle((left, top, left + width, top + 28), radius=9, fill=PAPER, outline=INK, width=2)
            draw.text((left + 10, top + 1), text, font=font, fill=INK)
        draw_niki(draw, sx, sy, facing, frame, talking)
        if emote:
            font = self.font(26)
            wide = max(44, int(font.getlength(emote)) + 18)
            bx, by = min(sx + TILE - 14, W - wide - 2), max(2, sy - 30)
            draw.rounded_rectangle((bx, by, bx + wide, by + 36), radius=10, fill=PAPER, outline=INK, width=3)
            draw.text((bx + wide / 2 - font.getlength(emote) / 2, by + 1), emote, font=font, fill=INK)

    def _draw_overlays(self, ask) -> None:
        draw = ImageDraw.Draw(self.frame)
        if self.image is not None:
            picture = self.image
            x, y = (W - picture.width) // 2, (MAP_H - picture.height) // 2
            draw.rectangle((x - 10, y - 10, x + picture.width + 10, y + picture.height + 10), fill=PAPER, outline=INK, width=4)
            self.frame.paste(picture, (x, y))
        menu = self.menu or (ask and {"title": "", "options": ask["options"], "index": ask.get("index", 0)})
        if not menu:
            return
        font, row = self.font(30), 50
        width = int(min(900 if menu.get("wide") else 560, max([font.getlength(o) for o in menu["options"]]
                                 + [font.getlength(menu["title"]) + 20, 180]) + 110))
        total = len(menu["options"])
        first = max(0, min(menu["index"] - MENU_ROWS // 2, total - MENU_ROWS))
        shown = menu["options"][first:first + MENU_ROWS]
        height = len(shown) * row + (48 if menu["title"] else 0) + 28
        x1, y1 = W - 20, MAP_H - 12
        x0, y0 = x1 - width, y1 - height
        panel(draw, (x0, y0, x1, y1))
        y = y0 + 14
        if menu["title"]:
            draw.text((x0 + 26, y), menu["title"], font=self.font(26), fill=ACCENT)
            y += 44
        if first > 0:
            draw.polygon([(x1 - 40, y + 4), (x1 - 28, y + 4), (x1 - 34, y - 6)], fill=DIM)
        if first + MENU_ROWS < total:
            draw.polygon([(x1 - 40, y1 - 20), (x1 - 28, y1 - 20), (x1 - 34, y1 - 10)], fill=DIM)
        for i, option in enumerate(shown, start=first):
            if i == menu["index"]:
                draw.polygon([(x0 + 24, y + 12), (x0 + 42, y + 23), (x0 + 24, y + 34)], fill=INK)
            label = option
            while font.getlength(label) > width - 90 and len(label) > 1:
                label = label[:-2] + "…"
            draw.text((x0 + 58, y + 2), label, font=font, fill=INK)
            y += row

    def _draw_reader(self) -> None:
        """The message over the whole screen, for reading something long."""
        draw = ImageDraw.Draw(self.frame)
        draw.rectangle((0, 0, W, H), fill=INK)
        panel(draw, (12, 10, W - 12, H - 10))
        draw.text((44, 26), self.speaker, font=self.font(22), fill=ACCENT if self.speaker == "Niki" else DIM)
        font = self.font(32)
        for i, line in enumerate(self.pages[self.page]):
            draw.text((44, 62 + i * 48), line, font=font, fill=INK)
        draw.text((44, H - 48), T(f"↑↓ 翻頁   A 下一頁   X 縮小   B 關閉      {self.page + 1}/{len(self.pages)}"),
                  font=self.font(20), fill=DIM)

    def _draw_box(self, call: str, station, ask) -> None:
        draw = ImageDraw.Draw(self.frame)
        draw.rectangle(BOX, fill=INK)
        panel(draw, (12, MAP_H + 10, W - 12, H - 10))
        font, small = self.font(32), self.font(22)
        left, top = 44, MAP_H + 26
        if ask is not None and not self.pages:
            draw.text((left, top), "Niki", font=small, fill=ACCENT)
            for i, line in enumerate(self.wrap(ask["question"], font, W - 2 * 56)[:LINES_PER_PAGE]):
                draw.text((left, top + 34 + i * 46), line, font=font, fill=INK)
        elif self.pages:
            draw.text((left, top), self.speaker, font=small, fill=ACCENT if self.speaker == "Niki" else DIM)
            remaining = int(self.typed)
            for i, line in enumerate(self.pages[self.page]):
                shown = line[:max(0, remaining)]
                remaining -= len(line)
                draw.text((left, top + 34 + i * 46), shown, font=font, fill=INK)
            if self._typing_done() and int(self.clock * 2) % 2 == 0:
                more = self.page + 1 < len(self.pages) or self.entries
                x, y = W - 64, H - 50
                draw.polygon([(x, y), (x + 22, y), (x + 11, y + 14)] if more
                             else [(x + 2, y - 4), (x + 20, y - 4), (x + 20, y + 14), (x + 2, y + 14)], fill=INK)
        else:
            if self.mood == "listening":
                headline = {"tv": "聆聽中… 說出想看什麼(A 送出,B 取消)",
                            "mail": "聆聽中… 寫給誰、要說什麼(A 送出,B 取消)",
                            "music": "聆聽中… 說出想聽的歌或歌手(A 送出,B 取消)",
                            "calendar": "聆聽中… 說出要登記的事和時間(A 送出,B 取消)",
                            "goal": "聆聽中… 說出目標要怎麼改(A 送出,B 取消)",
                            "find": "聆聽中… 說出要找的檔案(A 送出,B 取消)",
                            "rework": "聆聽中… 說出要怎麼修改(A 送出,B 取消)",
                            "add": "聆聽中… 說出要追加的指示(A 送出,B 取消)",
                            "redo": "聆聽中… 說出哪裡要改(A 送出,B 取消)",
                            "task": "聆聽中… 說出要交辦的事(A 送出,B 取消)"}.get(
                                self.hooks.listening_for(), "聆聽中… 放開 Y 送出")
                colour = GOOD
            elif call != "idle":
                seconds = int(self.hooks.call_seconds())
                label = {"connecting": "接通中…", "listening": "通話中:請說話", "speaking": "通話中:Niki 說話中"}[call]
                headline, colour = f"{label}   {seconds // 60}:{seconds % 60:02d}", GOOD if call != "connecting" else WARN
            elif self.hooks.busy_text():
                headline, colour = self.hooks.busy_text(), WARN
            elif station and station.get("kind") == "helper":
                helper = station["helper"]
                headline = (f"{helper['title']}:有問題要問你,按 A" if helper["asking"]
                            else f"{helper['title']}:{helper['stage']}")
                colour = WARN if helper["asking"] else INK
            elif station and station.get("kind") == "worker" and (station.get("worker") or {}).get("asking"):
                headline, colour = f"{station['worker']['title']}:有問題要問你,按 A", WARN
            elif station and station.get("kind") == "worker" and station.get("worker"):
                worker = station["worker"]
                headline, colour = f"{worker['title']}:{stage_label(worker['stage'])}", INK
            elif station and station.get("kind") == "worker" and station.get("parked"):
                done = station["parked"]["status"] == "done"
                state = "做完了" if done else "還沒做" if station["parked"]["status"] == "todo" else "沒有完成"
                headline = f"{station['parked']['title']}:{state},按 A 看"
                colour = GOOD if done else WARN
            elif station and station.get("kind") == "worker":
                headline, colour = "空的工作桌", DIM
            elif station:
                headline, colour = f"{station['name']}:按 A", INK
            elif getattr(self, "_tv_loading", ""):
                headline = f"電視載入中… {self._tv_loading}"
                while len(headline) > 8 and font.getlength(headline) > W - 2 * 56:
                    headline = headline[:-2] + "…"
                colour = WARN
            elif getattr(self, "_tv_behind", ""):
                headline = f"電視播放中(Fn 回到影片):{self._tv_behind}"
                while len(headline) > 8 and font.getlength(headline) > W - 2 * 56:
                    headline = headline[:-2] + "…"
                colour = DIM
            elif getattr(self, "_music", None):
                headline = f"♪ {self._music['title']}" + (f":{self._music['now']}" if self._music.get("now") else "")
                while len(headline) > 8 and font.getlength(headline) > W - 2 * 56:
                    headline = headline[:-2] + "…"
                colour = DIM
            else:
                headline, colour = "", INK
            if headline:
                headline = T(headline)
                while len(headline) > 8 and font.getlength(headline) > W - 2 * 56:
                    headline = headline[:-2] + "…"
                draw.text((left, top + 30), headline, font=font, fill=colour)
            if self.b_held_since is not None:
                progress = min(1.0, (self.clock - self.b_held_since) / HOLD_TO_LEAVE_S)
                draw.text((left, top + 84), T("繼續按住 B 離開"), font=small, fill=DIM)
                draw.rectangle((left + 200, top + 92, left + 200 + int(240 * progress), top + 106), fill=WARN)
        hint = ("↑↓ 選擇   A 確定   B 取消" if (self.menu or ask is not None)
                else f"↑↓ 翻頁   A 下一頁   X 全螢幕   B 關閉      {self.page + 1}/{len(self.pages)}" if len(self.pages) > 1
                else "方向鍵/搖桿 移動   A 繼續" if self._passing()
                else "A 繼續   X 全螢幕   B 關閉" if self.pages
                else ("說完按 A 送出   B 取消" if self.hooks.listening_for() else "說完放開 Y 送出") if call == "expecting"
                else "連按 Y 掛斷" if call != "idle"
                else "方向鍵/搖桿 移動   A 互動   按住 Y 說話   連按 Y 通話   SELECT 紀錄   長按 B 離開")
        hint, small_font = T(hint), self.font(20)
        while len(hint) > 8 and small_font.getlength(hint) > W - 2 * 40:
            hint = hint[:-2] + "…"
        draw.text((left, H - 48), hint, font=small_font, fill=DIM)

    def _draw_room(self) -> Image.Image:
        room = Image.new("RGB", (W, H), INK)
        draw = ImageDraw.Draw(room)
        for ty in range(ROWS):
            for tx in range(COLS):
                x, y = tx * TILE, ty * TILE
                if ty == 0:
                    draw.rectangle((x, y, x + TILE, y + TILE), fill=WALL)
                    draw.rectangle((x, y + TILE - 10, x + TILE, y + TILE), fill=WALL_TRIM)
                else:
                    draw.rectangle((x, y, x + TILE, y + TILE), fill=FLOOR_A if (tx + ty) % 2 else FLOOR_B)
        rug = self.office.get("rug")
        if rug:
            left, top, right, bottom = rug
            for ty in range(top, bottom + 1):
                for tx in range(left, right + 1):
                    draw.rectangle((tx * TILE, ty * TILE, tx * TILE + TILE, ty * TILE + TILE),
                                   fill=RUG_A if (tx + ty) % 2 else RUG_B)
            draw.rectangle((left * TILE, top * TILE, (right + 1) * TILE - 1, (bottom + 1) * TILE - 1),
                           outline=(110, 160, 148), width=4)
        for item in self.office.get("decor", []):
            FURNITURE[item["kind"]](draw, item["tile"][0] * TILE, item["tile"][1] * TILE, 1)
        for station in self.office["stations"]:
            x, y = station["tiles"][0]
            FURNITURE[station["kind"]](draw, x * TILE, y * TILE, len(station["tiles"]))
        for (dx, dy), _ in WORKER_DESKS[1:]:             # (the first is the office's own desk)
            draw_desk(draw, dx * TILE, dy * TILE, 3)
        return room


# -- Pixel art ------------------------------------------------------------------

def px(draw, ox: int, oy: int, x: int, y: int, w: int, h: int, colour) -> None:
    """A block of art pixels at (x, y) on the 16x16 grid of the tile at (ox, oy)."""
    draw.rectangle((ox + x * P, oy + y * P, ox + (x + w) * P - 1, oy + (y + h) * P - 1), fill=colour)


def panel(draw, box) -> None:
    draw.rounded_rectangle(box, radius=14, fill=PAPER, outline=INK, width=4)
    inner = (box[0] + 8, box[1] + 8, box[2] - 8, box[3] - 8)
    draw.rounded_rectangle(inner, radius=9, outline=(200, 196, 186), width=2)


def draw_niki(draw, ox: int, oy: int, facing: str, frame: int, talking: bool, look=None) -> None:
    HAIR, OUTFIT, OUTFIT_DARK, PIN = look or (globals()["HAIR"], globals()["OUTFIT"],
                                              globals()["OUTFIT_DARK"], globals()["PIN"])
    draw.ellipse((ox + 12, oy + 52, ox + 52, oy + 64), fill=SHADOW)
    lift = frame                                    # a leg lifts on alternate frames
    px(draw, ox, oy, 5, 13, 2, 3 - lift, OUTFIT_DARK)
    px(draw, ox, oy, 9, 13, 2, 2 + lift, OUTFIT_DARK)
    px(draw, ox, oy, 4, 9, 8, 5, OUTFIT)             # body
    px(draw, ox, oy, 3, 2, 10, 8, SKIN)              # head
    if facing == "up":
        px(draw, ox, oy, 3, 1, 10, 8, HAIR)
    else:
        px(draw, ox, oy, 3, 1, 10, 3, HAIR)
        if facing in ("down", "right"):
            px(draw, ox, oy, 3, 4, 1, 4, HAIR)
        if facing in ("down", "left"):
            px(draw, ox, oy, 12, 4, 1, 4, HAIR)
        if facing == "left":
            px(draw, ox, oy, 10, 4, 3, 5, HAIR)
        if facing == "right":
            px(draw, ox, oy, 3, 4, 3, 5, HAIR)
        eyes = {"down": (5, 10), "left": (4, 7), "right": (8, 11)}[facing]
        for ex in eyes:
            px(draw, ox, oy, ex, 6, 1, 2, INK)
        mouth_x = {"down": 7, "left": 5, "right": 9}[facing]
        if talking and frame:
            px(draw, ox, oy, mouth_x, 8, 2, 1, (150, 60, 60))
    px(draw, ox, oy, 11, 0, 2, 2, PIN)               # her hairpin
    hand = {"up": (3, 12), "down": (3, 12), "left": (5, 5), "right": (10, 10)}[facing]
    for hx in set(hand):
        px(draw, ox, oy, hx, 10, 1, 3, SKIN)


def draw_portrait(draw, mouth: int, eyes: str, lift: int, call: str) -> None:
    """Niki from the shoulders up, large, in the middle of the room: the same
    girl as the small one, on a 24-wide grid of 16 px art pixels."""
    u = PORTRAIT_U
    ox, oy = (W - 24 * u) // 2, 44

    def g(x, y, w, h, colour) -> None:
        draw.rectangle((ox + int(x * u), oy + int(y * u), ox + int((x + w) * u) - 1, oy + int((y + h) * u) - 1),
                       fill=colour)

    blush, lip, tongue, white = (244, 178, 170), (150, 60, 60), (226, 120, 120), (255, 255, 255)
    g(3, 22, 18, 7, OUTFIT)                         # shoulders (they stay put)
    g(3, 22, 18, 1, OUTFIT_DARK)
    g(10, 22, 4, 2, PAPER)                          # collar
    g(10, 18, 4, 4, SKIN)                           # neck
    oy -= 6 * lift                                  # her head lifts as she speaks or nods
    g(2, 3, 20, 14, HAIR)                           # hair behind the head
    g(2, 17, 3, 3, HAIR)
    g(19, 17, 3, 3, HAIR)
    g(5, 5, 14, 14, SKIN)                           # face
    g(4, 7, 1, 10, SKIN)
    g(19, 7, 1, 10, SKIN)
    g(6, 19, 12, 1, SKIN)                           # chin
    g(3, 2, 18, 5, HAIR)                            # fringe
    g(4, 1, 16, 1, HAIR)
    g(3, 7, 3, 3, HAIR)
    g(18, 7, 3, 3, HAIR)
    g(8, 7, 2, 1, HAIR)
    g(13, 7, 3, 1, HAIR)
    g(18, 0, 3, 3, PIN)                             # her hairpin
    g(19, 1, 1, 1, (250, 200, 110))
    for ex in (7, 14):
        if eyes == "open":
            g(ex, 10, 3, 4, INK)
            g(ex, 10, 1, 1, white)
            g(ex + 2, 13, 1, 1, (90, 96, 130))
        elif eyes == "wide":                        # looking forward to it: big, bright eyes
            g(ex, 9.5, 3, 4.5, INK)
            g(ex, 9.5, 1.5, 1.5, white)
            g(ex + 2, 12.5, 1, 1, white)
            g(ex + 1.5, 13, 0.5, 0.5, (150, 170, 230))
        elif eyes == "happy":                       # ^ ^
            g(ex, 12, 1, 1, INK)
            g(ex + 1, 11, 1, 1, INK)
            g(ex + 2, 12, 1, 1, INK)
        else:                                       # closed, or a blink
            g(ex, 12, 3, 1, INK)
    if call == "listening":
        g(7, 8.5, 3, 0.5, HAIR)                     # brows up: paying attention
        g(14, 8.5, 3, 0.5, HAIR)
    elif call == "expecting":
        g(7, 8, 3, 0.5, HAIR)                       # brows high: go on, tell me
        g(14, 8, 3, 0.5, HAIR)
        g(4.5, 14, 3, 1.5, blush)                   # rosier
        g(16.5, 14, 3, 1.5, blush)
    g(5, 14, 2, 1, blush)
    g(17, 14, 2, 1, blush)
    if mouth == 0:
        g(10.5, 16, 3, 0.5, lip)
        if call != "connecting":                    # a little smile
            g(10, 15.5, 0.5, 0.5, lip)
            g(13.5, 15.5, 0.5, 0.5, lip)
    elif mouth == 1 and call == "expecting":        # a small open smile
        g(10.5, 15.5, 3, 1.5, lip)
        g(11, 16, 2, 1, tongue)
        g(10, 15, 0.5, 0.5, lip)
        g(13.5, 15, 0.5, 0.5, lip)
    elif mouth == 1:
        g(11, 15.5, 2, 1, lip)
    elif mouth == 2:
        g(10.5, 15, 3, 2, lip)
        g(11, 16, 2, 1, tongue)
    else:
        g(10, 14.5, 4, 3, lip)
        g(10.5, 14.5, 3, 0.5, white)
        g(11, 16, 2, 1.5, tongue)


def draw_tv(draw, ox, oy, tiles) -> None:
    width = tiles * 16
    px(draw, ox, oy, 3, 2, width - 6, 10, INK)                  # the set
    px(draw, ox, oy, 4, 3, width - 8, 8, (56, 70, 100))         # the screen
    px(draw, ox, oy, 5, 4, 6, 1, (120, 150, 200))               # a glint
    px(draw, ox, oy, width // 2 - 1, 12, 2, 2, INK)             # the foot
    px(draw, ox, oy, 6, 14, width - 12, 2, (110, 82, 58))       # the low table


def draw_jukebox(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 3, 3, 10, 13, (150, 60, 70))       # cabinet
    px(draw, ox, oy, 4, 2, 8, 1, (150, 60, 70))         # rounded top
    px(draw, ox, oy, 4, 3, 8, 4, (250, 200, 110))       # the lit arch
    px(draw, ox, oy, 5, 4, 6, 2, (240, 120, 160))
    px(draw, ox, oy, 4, 8, 8, 1, (220, 220, 230))       # the row of buttons
    for column in range(4):
        px(draw, ox, oy, 5 + column * 2, 10, 1, 4, (90, 36, 44))    # speaker grille
    px(draw, ox, oy, 3, 15, 10, 1, (90, 36, 44))


def draw_mailbox(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 7, 9, 2, 7, (110, 90, 70))
    px(draw, ox, oy, 3, 3, 10, 7, (196, 70, 60))
    px(draw, ox, oy, 3, 3, 10, 2, (160, 50, 44))
    px(draw, ox, oy, 5, 6, 6, 1, INK)
    px(draw, ox, oy, 11, 5, 3, 2, (140, 140, 150))     # the flag, down


def draw_calendar(draw, ox, oy, tiles) -> None:
    width = tiles * 16
    px(draw, ox, oy, 3, 2, width - 6, 11, PAPER)
    px(draw, ox, oy, 3, 2, width - 6, 3, (204, 72, 62))
    for row in range(3):
        for col in range(width // 4 - 2):
            px(draw, ox, oy, 5 + col * 4, 6 + row * 2, 2, 1, (170, 170, 180))
    px(draw, ox, oy, 13, 8, 2, 1, ACCENT)


def draw_blackboard(draw, ox, oy, tiles) -> None:
    """A blackboard on the wall: wooden frame, chalk lines, a tick, and chalk on the ledge."""
    width = tiles * 16
    wood, slate, chalk = (150, 106, 66), (44, 74, 62), (226, 232, 222)
    px(draw, ox, oy, 1, 1, width - 2, 12, wood)
    px(draw, ox, oy, 2, 2, width - 4, 10, slate)
    for row, length in enumerate((14, 18, 11)):
        px(draw, ox, oy, 6, 4 + row * 3, min(length, width - 10), 1, chalk)
        px(draw, ox, oy, 4, 4 + row * 3, 1, 1, (240, 214, 120) if row else (150, 214, 150))
    px(draw, ox, oy, 1, 13, width - 2, 1, (118, 82, 50))       # the ledge
    px(draw, ox, oy, width - 8, 12, 3, 1, chalk)


def draw_oldpc(draw, ox, oy, tiles) -> None:
    """An old beige computer on a little stand: the office's settings."""
    beige, shade, glass, glow = (222, 212, 188), (184, 172, 146), (24, 44, 34), (110, 230, 140)
    px(draw, ox, oy, 3, 11, 10, 2, (140, 100, 62))              # the stand
    px(draw, ox, oy, 4, 13, 1, 3, (110, 78, 48))
    px(draw, ox, oy, 11, 13, 1, 3, (110, 78, 48))
    px(draw, ox, oy, 2, 8, 12, 3, beige)                        # the case, with its disk slot
    px(draw, ox, oy, 2, 10, 12, 1, shade)
    px(draw, ox, oy, 8, 9, 4, 1, (90, 84, 72))
    px(draw, ox, oy, 3, 9, 1, 1, (230, 90, 70))
    px(draw, ox, oy, 3, 0, 10, 8, beige)                        # the monitor
    px(draw, ox, oy, 3, 7, 10, 1, shade)
    px(draw, ox, oy, 4, 1, 8, 5, glass)
    px(draw, ox, oy, 5, 2, 4, 1, glow)
    px(draw, ox, oy, 5, 4, 2, 1, glow)
    px(draw, ox, oy, 8, 4, 1, 1, glow)


def draw_desk(draw, ox, oy, tiles) -> None:
    width = tiles * 16
    px(draw, ox, oy, 1, 7, width - 2, 6, (150, 112, 78))
    px(draw, ox, oy, 1, 7, width - 2, 2, (176, 136, 96))
    px(draw, ox, oy, 2, 13, 2, 3, (110, 82, 58))
    px(draw, ox, oy, width - 4, 13, 2, 3, (110, 82, 58))
    middle = (tiles // 2) * 16
    px(draw, ox, oy, middle + 3, 2, 10, 7, INK)        # monitor
    px(draw, ox, oy, middle + 4, 3, 8, 5, (70, 90, 120))
    px(draw, ox, oy, middle + 7, 9, 2, 1, INK)
    px(draw, ox, oy, 4, 5, 5, 2, PAPER)                # papers
    px(draw, ox, oy, width - 9, 4, 3, 3, (204, 72, 62))  # a mug


def draw_arcade(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 3, 0, 10, 16, (52, 56, 76))
    px(draw, ox, oy, 4, 1, 8, 2, WARN)
    px(draw, ox, oy, 4, 4, 8, 5, (30, 34, 44))
    px(draw, ox, oy, 5, 5, 2, 2, GOOD)
    px(draw, ox, oy, 9, 6, 2, 2, (224, 60, 50))
    px(draw, ox, oy, 4, 10, 8, 2, (90, 96, 120))
    px(draw, ox, oy, 5, 9, 1, 2, (224, 60, 50))
    px(draw, ox, oy, 9, 10, 1, 1, WARN)
    px(draw, ox, oy, 11, 10, 1, 1, ACCENT)


def draw_sofa(draw, ox, oy, tiles) -> None:
    width = tiles * 16
    px(draw, ox, oy, 1, 3, width - 2, 5, (60, 132, 128))
    px(draw, ox, oy, 1, 7, width - 2, 6, (76, 156, 150))
    px(draw, ox, oy, 0, 6, 2, 8, (48, 112, 108))
    px(draw, ox, oy, width - 2, 6, 2, 8, (48, 112, 108))
    px(draw, ox, oy, width // 2 - 1, 7, 1, 6, (60, 132, 128))
    px(draw, ox, oy, 4, 5, 4, 3, WARN)


def draw_cabinet(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 3, 1, 10, 15, (120, 130, 148))
    px(draw, ox, oy, 3, 1, 10, 1, (150, 160, 178))
    for drawer in range(3):
        y = 3 + drawer * 4
        px(draw, ox, oy, 4, y, 8, 3, (168, 178, 196))
        px(draw, ox, oy, 7, y + 1, 2, 1, (70, 78, 96))
    px(draw, ox, oy, 5, 0, 4, 1, PAPER)        # a file left on top


def draw_plant(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 5, 10, 6, 5, (176, 110, 80))
    px(draw, ox, oy, 4, 9, 8, 2, (196, 128, 94))
    for x, y, w, h in ((6, 2, 4, 8), (3, 4, 3, 5), (10, 4, 3, 5), (5, 1, 2, 3), (9, 1, 2, 3)):
        px(draw, ox, oy, x, y, w, h, (72, 150, 96))
    px(draw, ox, oy, 7, 4, 2, 4, (96, 176, 116))


def draw_window(draw, ox, oy, tiles) -> None:
    px(draw, ox, oy, 2, 2, 12, 9, (230, 236, 244))
    px(draw, ox, oy, 3, 3, 10, 7, (150, 200, 232))
    px(draw, ox, oy, 7, 3, 1, 7, (230, 236, 244))
    px(draw, ox, oy, 3, 6, 10, 1, (230, 236, 244))


FURNITURE = {"tv": draw_tv, "jukebox": draw_jukebox, "cabinet": draw_cabinet, "mailbox": draw_mailbox, "calendar": draw_calendar, "blackboard": draw_blackboard, "oldpc": draw_oldpc, "desk": draw_desk, "arcade": draw_arcade,
             "sofa": draw_sofa, "plant": draw_plant, "window": draw_window}


def fit_picture(path: str):
    picture = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    picture.thumbnail((W - 160, MAP_H - 80))
    return picture
