"""2048 in a floating window over the Brick's office.

The rules (Game2048) started as Muse's own prototype on the Brick; the office
(office.py) opens the game from the arcade machine. Nothing here touches the
screen, the network or the disk: the office hands in a frame to draw on, says
how long ago the last move was, and keeps the saved game.

A move is shown in two beats: the tiles slide to where they end up (SLIDE_S),
then the merged ones swell for a moment while the new tile grows in (POP_S).
Only the board is drawn again for each frame of that, from ready-made tiles.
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
BOARD_BOX = (BOARD_X, BOARD_Y, BOARD_X + BOARD, BOARD_Y + BOARD)
HEADER_BOX = (WIN[0], WIN[1], WIN[2], BOARD_Y)
FOOTER_BOX = (WIN[0], BOARD_Y + BOARD, WIN[2], WIN[3])
SLIDE_S, POP_S = 0.15, 0.13
MOVE_S = SLIDE_S + POP_S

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
    """One row slid to the left; a tile merges at most once a move. Returns the new
    row, the score gained and, for each tile, (from, to, value).
    [2, 2, 4, 4] -> [4, 8, 0, 0], 12; [4, 4, 4, 4] -> [8, 8, 0, 0], 16."""
    tiles = [(i, v) for i, v in enumerate(row) if v]
    out, gained, moves, k = [], 0, [], 0
    while k < len(tiles):
        i, v = tiles[k]
        moves.append((i, len(out), v))
        if k + 1 < len(tiles) and tiles[k + 1][1] == v:
            moves.append((tiles[k + 1][0], len(out), v))
            out.append(v * 2)
            gained += v * 2
            k += 2
        else:
            out.append(v)
            k += 1
    return out + [0] * (4 - len(out)), gained, moves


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
                self.spawned, self.moves, self.merged = None, [], set()
        except (TypeError, ValueError):
            pass

    def saved(self) -> dict:
        return {"board": self.board, "score": self.score, "best": self.best, "kept_going": self.kept_going}

    def new_game(self) -> None:
        self.board = [[0] * 4 for _ in range(4)]
        self.score, self.kept_going, self.spawned = 0, False, None
        self.moves, self.merged = [], set()     # the last move: ((row, col) from, (row, col) to, value); cells merged into
        self.spawn()
        self.spawn()
        self.spawned = None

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
        new = [[0] * 4 for _ in range(4)]
        gained, moves, merged = 0, [], set()
        for n in range(4):
            def cell(i, n=n) -> tuple:                  # place i along line n, counted from the wall slid towards
                i = 3 - i if back else i
                return (n, i) if across else (i, n)
            slid, g, line_moves = _slide_row([self.board[cell(i)[0]][cell(i)[1]] for i in range(4)])
            gained += g
            for i, value in enumerate(slid):
                new[cell(i)[0]][cell(i)[1]] = value
            seen = set()
            for src, dst, value in line_moves:
                moves.append((cell(src), cell(dst), value))
                if dst in seen:
                    merged.add(cell(dst))
                seen.add(dst)
        if new == self.board:
            return False
        self.board, self.moves, self.merged = new, moves, merged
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


_tiles: dict = {}


def _tile(value: int, font):
    """A ready-made tile: (picture, its rounded shape)."""
    if value not in _tiles:
        fill, ink = TILE_COLOURS.get(value, ((60, 58, 50), LIGHT))
        picture = Image.new("RGB", (CELL, CELL), fill)
        shape = Image.new("L", (CELL, CELL), 0)
        ImageDraw.Draw(shape).rounded_rectangle((0, 0, CELL - 1, CELL - 1), radius=10, fill=255)
        text = str(value)
        face = font({1: 60, 2: 56, 3: 46, 4: 38}.get(len(text), 30))
        box = face.getbbox(text)
        ImageDraw.Draw(picture).text(((CELL - (box[2] - box[0])) / 2 - box[0], (CELL - (box[3] - box[1])) / 2 - box[1]),
                                     text, font=face, fill=ink)
        _tiles[value] = (picture, shape)
    return _tiles[value]


def _xy(row: float, col: float) -> tuple:
    return BOARD_X + GAP + col * (CELL + GAP), BOARD_Y + GAP + row * (CELL + GAP)


def _put(frame, value: int, row: float, col: float, font, scale: float = 1.0) -> None:
    picture, shape = _tile(value, font)
    x, y = _xy(row, col)
    if abs(scale - 1.0) > 0.01:
        size = max(2, round(CELL * scale))
        picture, shape = picture.resize((size, size), Image.BILINEAR), shape.resize((size, size), Image.BILINEAR)
        x, y = x + (CELL - size) / 2, y + (CELL - size) / 2
    left, top = round(x), round(y)
    box = (max(left, BOARD_X), max(top, BOARD_Y), min(left + picture.width, BOARD_X + BOARD), min(top + picture.height, BOARD_Y + BOARD))
    if (box[0] - left, box[1] - top, box[2] - left, box[3] - top) != (0, 0) + picture.size:    # a swollen tile at the edge
        cut = (box[0] - left, box[1] - top, box[2] - left, box[3] - top)
        picture, shape = picture.crop(cut), shape.crop(cut)
    frame.paste(picture, box[:2], shape)


def _header(frame, game: Game2048, font) -> None:
    """The title and the two scores, over whatever was there."""
    draw = ImageDraw.Draw(frame)
    left, top, right, _ = WIN
    draw.rectangle((left + 24, top + 16, right - 24, BOARD_Y - 6), fill=PAPER)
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


def _base(game: Game2048, status: str, room, font):
    """Everything that stays still: the darkened room, the window, the score, an empty board."""
    frame = room.copy()
    draw = ImageDraw.Draw(frame)
    left, top, right, bottom = WIN
    draw.rounded_rectangle((left + 8, top + 10, right + 8, bottom + 10), radius=20, fill=(12, 13, 18))   # its shadow
    draw.rounded_rectangle(WIN, radius=20, fill=PAPER, outline=INK, width=4)
    _header(frame, game, font)
    small = font(22)
    draw.rounded_rectangle((BOARD_X, BOARD_Y, BOARD_X + BOARD - 1, BOARD_Y + BOARD - 1), radius=14, fill=BOARD_BG)
    for r in range(4):
        for c in range(4):
            x0, y0 = _xy(r, c)
            draw.rounded_rectangle((x0, y0, x0 + CELL - 1, y0 + CELL - 1), radius=10, fill=EMPTY_CELL)
    hint = T({"playing": "方向鍵 移動   X 重新開始   B 關閉", "won": "A 繼續玩   X 重新開始   B 關閉",
              "over": "A 再玩一局   B 關閉"}[status])
    draw.text((left + (right - left - small.getlength(hint)) / 2, bottom - 44), hint, font=small, fill=DIM)
    return frame


def draw(frame, game: Game2048, font, view: dict, since: float | None = None) -> list:
    """Bring the frame up to date and return the boxes that changed. `view` holds the
    darkened room under "backdrop" and what this function keeps between frames;
    `since` is how long ago the last move was made, None once it has been shown."""
    moving = since is not None and since < MOVE_S and bool(game.moves)
    status = "playing" if moving else game.status       # the end of a game is told once the tiles have landed
    key = (game.score, game.best, status, T("分數"))
    boxes = [BOARD_BOX]
    if view.get("key") != key or view.get("base") is None:
        fresh = view.get("base") is None
        old = view.get("key") or (None, None, None, None)
        old_status = old[2]
        if fresh or old[2:] != key[2:]:
            view["base"] = _base(game, status, view["backdrop"], font)
            view["empty"] = view["base"].crop(BOARD_BOX)
        else:
            _header(view["base"], game, font)           # only the score moved on
        view["key"] = key
        if fresh:
            frame.paste(view["base"], (0, 0))
            boxes = [(0, 0, W, H)]
        else:
            for box in (HEADER_BOX,) + ((FOOTER_BOX,) if status != old_status else ()):
                frame.paste(view["base"].crop(box), box[:2])
                boxes.append(box)
    frame.paste(view["empty"], BOARD_BOX[:2])
    if moving and since < SLIDE_S:
        u = since / SLIDE_S
        u = 1 - (1 - u) ** 2                            # quick away, soft landing
        for (r0, c0), (r1, c1), value in game.moves:
            _put(frame, value, r0 + (r1 - r0) * u, c0 + (c1 - c0) * u, font)
    else:
        u = (since - SLIDE_S) / POP_S if moving else 1.0
        swollen = []
        for r in range(4):
            for c in range(4):
                value = game.board[r][c]
                if not value:
                    continue
                if moving and (r, c) == game.spawned:
                    if u > 0.15:
                        _put(frame, value, r, c, font, 0.2 + 0.8 * u)
                elif moving and (r, c) in game.merged:
                    swollen.append((value, r, c))
                else:
                    _put(frame, value, r, c, font)
        for value, r, c in swollen:                     # on top of their neighbours
            _put(frame, value, r, c, font, 1.0 + 0.16 * (1 - abs(2 * u - 1)))
    if status != "playing":
        veil = Image.new("RGB", (BOARD, BOARD), PAPER)
        mask = Image.new("L", (BOARD, BOARD), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, BOARD - 1, BOARD - 1), radius=14, fill=255)
        frame.paste(Image.blend(frame.crop(BOARD_BOX).convert("RGB"), veil, 0.72), BOARD_BOX[:2], mask)
        pen, mid = ImageDraw.Draw(frame), font(26)
        title = T("湊出 2048 了!") if status == "won" else T("沒有地方可以動了")
        face = font(46)
        pen.text((BOARD_X + (BOARD - face.getlength(title)) / 2, BOARD_Y + BOARD / 2 - 70), title, font=face,
                 fill=GOOD if status == "won" else WARN)
        line = T("分數") + " " + str(game.score)
        pen.text((BOARD_X + (BOARD - mid.getlength(line)) / 2, BOARD_Y + BOARD / 2 + 6), line, font=mid, fill=INK)
    return boxes
