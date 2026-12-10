"""2048 in a floating window over the Brick's office.

The engine (Game2048) started as Muse's own prototype on the Brick; the office
(office.py) opens it from the arcade machine. Nothing here touches the screen,
the network or the disk: the office hands in a frame to draw on and keeps the
saved game.
"""

from __future__ import annotations

import random

from PIL import Image, ImageDraw

from i18n import T

W, H = 1024, 768
WIN = (150, 24, 874, 744)       # the window: the office stays visible around it
CELL, GAP = 124, 12
BOARD = 4 * CELL + 5 * GAP      # the board with its frame: 556 square
BOARD_X = WIN[0] + (WIN[2] - WIN[0] - BOARD) // 2
BOARD_Y = WIN[1] + 104

INK = (38, 40, 48)
PAPER = (250, 248, 242)
DIM = (120, 124, 136)
LIGHT = (249, 246, 242)
BOARD_BG = (187, 173, 160)
EMPTY_CELL = (205, 193, 180)
GOOD, WARN = (60, 160, 110), (204, 82, 82)

TILE_COLOURS = {
    2: ((238, 228, 218), INK), 4: ((237, 224, 200), INK), 8: ((242, 177, 121), LIGHT), 16: ((245, 149, 99), LIGHT),
    32: ((246, 124, 95), LIGHT), 64: ((246, 94, 59), LIGHT), 128: ((237, 207, 114), LIGHT), 256: ((237, 204, 97), LIGHT),
    512: ((237, 200, 80), LIGHT), 1024: ((237, 197, 63), LIGHT), 2048: ((237, 194, 46), LIGHT),
}


def _slide_row(row) -> tuple:
    """One row slid to the left; a tile merges at most once a move.
    [2, 2, 4, 4] -> ([4, 8, 0, 0], 12); [4, 4, 4, 4] -> ([8, 8, 0, 0], 16)."""
    tiles = [v for v in row if v]
    out, gained, i = [], 0, 0
    while i < len(tiles):
        if i + 1 < len(tiles) and tiles[i] == tiles[i + 1]:
            out.append(tiles[i] * 2)
            gained += tiles[i] * 2
            i += 2
        else:
            out.append(tiles[i])
            i += 1
    return out + [0] * (4 - len(out)), gained


class Game2048:
    """The game itself: no drawing, no input, no files."""

    def __init__(self, saved: dict | None = None, rng=None):
        self.rng = rng or random.Random()
        self.best = 0
        self.new_game()
        self._restore(saved or {})

    def _restore(self, saved: dict) -> None:
        try:
            self.best = max(0, int(saved.get("best", 0)))
            board = saved.get("board")
            if (isinstance(board, list) and len(board) == 4
                    and all(isinstance(r, list) and len(r) == 4 and all(isinstance(v, int) and v >= 0 for v in r)
                            for r in board) and any(v for r in board for v in r)):
                self.board = [list(r) for r in board]
                self.score = max(0, int(saved.get("score", 0)))
                self.kept_going = bool(saved.get("kept_going"))
                self.spawned = None
        except (TypeError, ValueError):
            pass

    def saved(self) -> dict:
        return {"board": self.board, "score": self.score, "best": self.best, "kept_going": self.kept_going}

    def new_game(self) -> None:
        self.board = [[0] * 4 for _ in range(4)]
        self.score, self.kept_going, self.spawned = 0, False, None
        self.spawn()
        self.spawn()

    def spawn(self) -> bool:
        empty = [(r, c) for r in range(4) for c in range(4) if self.board[r][c] == 0]
        if not empty:
            return False
        r, c = self.rng.choice(empty)
        self.board[r][c] = 4 if self.rng.random() < 0.1 else 2
        self.spawned = (r, c)
        return True

    def slide(self, direction: str) -> bool:
        """up, down, left or right. True when the board changed; only then does a
        new tile appear, so pushing against a wall costs nothing."""
        if self.status != "playing" or direction not in ("up", "down", "left", "right"):
            return False
        across = direction in ("left", "right")
        back = direction in ("right", "down")
        lines = self.board if across else [[self.board[r][c] for r in range(4)] for c in range(4)]
        new, gained = [], 0
        for line in lines:
            slid, g = _slide_row(line[::-1] if back else line)
            new.append(slid[::-1] if back else slid)
            gained += g
        if not across:
            new = [[new[c][r] for c in range(4)] for r in range(4)]
        if new == self.board:
            return False
        self.board = new
        self.score += gained
        self.best = max(self.best, self.score)
        self.spawn()
        return True

    def can_move(self) -> bool:
        b = self.board
        return (any(0 in row for row in b)
                or any(b[r][c] == b[r][c + 1] for r in range(4) for c in range(3))
                or any(b[r][c] == b[r + 1][c] for r in range(3) for c in range(4)))

    @property
    def status(self) -> str:
        """playing, won (2048 made, not yet chosen to go on) or over."""
        if not self.kept_going and any(v >= 2048 for row in self.board for v in row):
            return "won"
        return "playing" if self.can_move() else "over"

    def signature(self) -> tuple:
        return (tuple(map(tuple, self.board)), self.score, self.best, self.status)


def backdrop(frame):
    """The office as it is, darkened: what stays visible around the window."""
    return Image.blend(frame.convert("RGB"), Image.new("RGB", frame.size, (20, 22, 30)), 0.55)


def draw(frame, game: Game2048, font) -> None:
    """The window, on a frame that already holds the darkened office. `font(size)`
    gives the office's font."""
    draw = ImageDraw.Draw(frame)
    left, top, right, bottom = WIN
    draw.rounded_rectangle((left + 8, top + 10, right + 8, bottom + 10), radius=20, fill=(12, 13, 18))   # its shadow
    draw.rounded_rectangle(WIN, radius=20, fill=PAPER, outline=INK, width=4)
    big, mid, small = font(52), font(26), font(22)
    draw.text((left + 34, top + 22), "2048", font=big, fill=INK)
    x = right - 34
    for label, value in ((T("最高"), game.best), (T("分數"), game.score)):
        number = str(value)
        width = max(mid.getlength(number), small.getlength(label)) + 36
        draw.rounded_rectangle((x - width, top + 20, x, top + 88), radius=10, fill=BOARD_BG)
        draw.text((x - width / 2 - small.getlength(label) / 2, top + 24), label, font=small, fill=(238, 228, 218))
        draw.text((x - width / 2 - mid.getlength(number) / 2, top + 50), number, font=mid, fill=LIGHT)
        x -= width + 12
    draw.rounded_rectangle((BOARD_X, BOARD_Y, BOARD_X + BOARD, BOARD_Y + BOARD), radius=14, fill=BOARD_BG)
    for r in range(4):
        for c in range(4):
            x0, y0 = BOARD_X + GAP + c * (CELL + GAP), BOARD_Y + GAP + r * (CELL + GAP)
            value = game.board[r][c]
            fill, ink = TILE_COLOURS.get(value, ((60, 58, 50), LIGHT)) if value else (EMPTY_CELL, INK)
            draw.rounded_rectangle((x0, y0, x0 + CELL, y0 + CELL), radius=10, fill=fill)
            if value:
                if (r, c) == game.spawned:              # the tile that has just appeared
                    draw.rounded_rectangle((x0, y0, x0 + CELL, y0 + CELL), radius=10, outline=(143, 122, 102), width=3)
                text = str(value)
                face = font({1: 60, 2: 56, 3: 46, 4: 38}.get(len(text), 30))
                box = face.getbbox(text)
                draw.text((x0 + (CELL - (box[2] - box[0])) / 2 - box[0], y0 + (CELL - (box[3] - box[1])) / 2 - box[1]),
                          text, font=face, fill=ink)
    status = game.status
    if status != "playing":
        veil = Image.new("RGB", (BOARD, BOARD), PAPER)
        area = frame.crop((BOARD_X, BOARD_Y, BOARD_X + BOARD, BOARD_Y + BOARD)).convert("RGB")
        mask = Image.new("L", (BOARD, BOARD), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, BOARD - 1, BOARD - 1), radius=14, fill=255)
        frame.paste(Image.blend(area, veil, 0.72), (BOARD_X, BOARD_Y), mask)
        title = T("湊出 2048 了!") if status == "won" else T("沒有地方可以動了")
        face = font(46)
        draw.text((BOARD_X + (BOARD - face.getlength(title)) / 2, BOARD_Y + BOARD / 2 - 70), title, font=face,
                  fill=GOOD if status == "won" else WARN)
        line = T("分數") + " " + str(game.score)
        draw.text((BOARD_X + (BOARD - mid.getlength(line)) / 2, BOARD_Y + BOARD / 2 + 6), line, font=mid, fill=INK)
    hint = T({"playing": "方向鍵 移動   X 重新開始   B 關閉", "won": "A 繼續玩   X 重新開始   B 關閉",
              "over": "A 再玩一局   B 關閉"}[status])
    draw.text((left + (right - left - small.getlength(hint)) / 2, bottom - 44), hint, font=small, fill=DIM)
