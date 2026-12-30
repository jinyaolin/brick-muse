"""The office: the room the Muse screen is, and the art it is drawn with.

The owner walks Niki (the Muse's character) around a small top-down room.
Furniture stands for things Muse can do: standing in front of a piece and
pressing A opens its menu, and each menu item is a sentence sent to Muse. The
room and its menus are data (office.json), and Muse can add menu items of its
own (state/office_menus.json, through the brick.office_menu command).

The room itself is drawn in the browser now (`web/room.js`): the interface is a
page, and this is what it is made of. Everything here is drawn with Pillow on a
16x16 grid of art pixels per tile, scaled up four times, and brickd hands the
page each piece as a PNG (/app/sprite/...) so there is one drawing of the room
and not two. The layout and the rules for where someone stands are here for the
same reason -- brickd works out where her helpers are standing by them.
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageOps

from i18n import T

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
