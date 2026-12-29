"""A picture over the whole screen: the Brick's document viewer.

Two things arrive here. A picture Niki sends with `brick.image` (a chart, a photo,
a web page she rendered): the office shows a small preview over the room, and A
opens it here. And a document the Brick typeset itself with `doctext` — a project
note already on the Brick, or text Niki sent with `brick.page` — which comes here
straight away, as a run of sheets.

Either way it fills the screen: the d-pad or the stick scrolls, A jumps a
screenful on (and off the foot of a sheet, to the next one; up off the top goes
back), X changes how big it is, B closes.

A picture is scaled once per zoom step and kept, so a frame is one crop and one
paste, which the Brick manages at its screen's pace. The source and the scaled
copy are both bounded (MAX_SOURCE_PIXELS, MAX_SCALED_PIXELS): a huge picture
then costs memory the Brick has, rather than all of it.
"""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageOps

from i18n import T

W, H = 1024, 768
# The Brick has about 450 MB free and brickd must stay small beside the Muse
# connection, so the picture is bounded on the way in. The closest zoom shows
# 2048 pixels across, so a source wider than MAX_SOURCE_WIDTH holds no more
# detail than the screen can use: measured on the Brick, these keep one picture
# under about 70 MB, where 16 MP sources reached 400 MB.
MAX_SOURCE_WIDTH = 2400
MAX_SOURCE_PIXELS = 8_000_000       # ~24 MB held as RGB
MAX_SCALED_PIXELS = 8_000_000       # ~24 MB; a zoom that wants more is reduced to this
HARD_MAX_PIXELS = 30_000_000        # past this it is refused: decoding it alone would cost the Brick too much
ZOOMS = ("page", "width", "close")  # the whole picture, its full width, twice that
SCROLL_SLOW, SCROLL_FAST = 340.0, 1400.0    # screen pixels a second, at the start and held
SCROLL_RAMP_S = 0.7
PAGE_OVERLAP = 70                   # pixels of the last screenful kept when A jumps on
HINT_S = 4.0                        # the keys and the caption show this long, then the picture alone

INK = (38, 40, 48)
PAPER = (250, 248, 242)
DIM = (150, 154, 166)
BACK = (24, 26, 32)                 # around a picture that does not fill the screen


def load(path: str, caption: str = "") -> "View":
    """The picture at `path`, ready to show. Raises what Pillow raises for one it
    cannot read."""
    with Image.open(path) as opened:
        width, height = opened.size                 # known before anything is decoded
        if width * height > HARD_MAX_PIXELS:
            raise ValueError(T("圖太大了({0}×{1})").format(width, height))
        shrink = _shrink(width, height)
        if shrink < 1.0:
            # A JPEG decodes smaller straight away; other formats ignore this and are resized below.
            opened.draft("RGB", (max(1, round(width * shrink)), max(1, round(height * shrink))))
        picture = ImageOps.exif_transpose(opened).convert("RGB")    # convert() detaches it from the file
    width, height = picture.size
    shrink = _shrink(width, height)
    if shrink < 1.0:
        picture = picture.resize((max(1, round(width * shrink)), max(1, round(height * shrink))), Image.BILINEAR)
    return View(picture, caption)


def document(doc, caption: str = "") -> "View":
    """A document `doctext` has laid out: its first sheet now, the rest drawn as they
    are turned to, so a forty-page report costs what one page costs."""
    return View(doc.page(0), caption, doc=doc)


def _shrink(width: int, height: int) -> float:
    """How much of a picture that size the Brick keeps: 1.0 for one it can hold whole."""
    return min(1.0, MAX_SOURCE_WIDTH / width, (MAX_SOURCE_PIXELS / (width * height)) ** 0.5)


class View:
    """One picture being read: the zoom, where in it we are, and that size of it."""

    def __init__(self, source: Image.Image, caption: str = "", doc=None):
        self.source = source
        self.caption = caption
        # A document (doctext.Doc) is many sheets of paper, drawn one at a time: A off
        # the foot of one turns to the next, up off the top of one turns back.
        self.doc = doc
        self.index = 0
        # A picture taller than the screen is a document: start at its full width, to read.
        self.zoom = 1 if source.height * W > source.width * H else 0
        self.x = self.y = 0.0
        self.scaled = source
        self.shown_at = 0.0             # office clock when the hint last started
        self._rescale()

    # -- The size of it -------------------------------------------------------

    def _scale(self) -> float:
        width, height = self.source.size
        page, full = min(W / width, H / height), W / width
        scale = {"page": page, "width": full, "close": max(full * 2, 1.0)}[ZOOMS[self.zoom]]
        scale = max(scale, page)                    # never smaller than the whole picture
        if width * scale * height * scale > MAX_SCALED_PIXELS:
            scale = (MAX_SCALED_PIXELS / (width * height)) ** 0.5
        return scale

    def _rescale(self, centre: tuple | None = None) -> None:
        scale = self._scale()
        width, height = self.source.size
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        self.scaled = self.source if size == self.source.size else self.source.resize(size, Image.BILINEAR)
        if centre is None:
            self.x = self.y = 0.0
        else:                                       # the same place stays in the middle
            self.x, self.y = centre[0] * size[0] - W / 2, centre[1] * size[1] - H / 2
        self._clamp()

    def _clamp(self) -> None:
        self.x = min(max(self.x, 0.0), max(0.0, self.scaled.width - W))
        self.y = min(max(self.y, 0.0), max(0.0, self.scaled.height - H))

    def close(self) -> None:
        """Let go of the pictures: the Brick has little memory to spare."""
        self.source = self.scaled = None
        if self.doc is not None:
            self.doc.close()

    def _turn(self, step: int, to_foot: bool = False) -> bool:
        """The sheet before or after this one, at the same zoom. False at either end,
        and for a picture, which is one sheet."""
        if self.doc is None or not 0 <= self.index + step < len(self.doc):
            return False
        self.index += step
        self.source = self.doc.page(self.index)     # the one before it is let go of in there
        self._rescale()                             # same zoom, the new sheet from its top
        if to_foot:
            self.y = max(0.0, self.scaled.height - H)
            self._clamp()
        return True

    @property
    def pages(self) -> int:
        return len(self.doc) if self.doc is not None else 1

    def _centre(self) -> tuple:
        return ((self.x + W / 2) / self.scaled.width, (self.y + H / 2) / self.scaled.height)

    def zoom_on(self) -> None:
        """The next size, keeping what is in the middle of the screen there. A step that
        would come out the same size is passed over: on a wide picture the whole of it
        and its full width are one and the same, and X must always do something."""
        centre, now = self._centre(), self._scale()
        for _ in range(len(ZOOMS)):
            self.zoom = (self.zoom + 1) % len(ZOOMS)
            if abs(self._scale() - now) > now * 0.02:
                break
        self._rescale(centre)

    @property
    def zoom_name(self) -> str:
        return {"page": "整頁", "width": "寬度", "close": "放大"}[ZOOMS[self.zoom]]

    # -- Moving about ---------------------------------------------------------

    def scroll(self, direction: str, dt: float, held_for: float) -> bool:
        """Held `direction` for `held_for` seconds moves faster the longer it is held.
        True when it actually moved."""
        if direction == "up" and self.y <= 0.0 and self._turn(-1, to_foot=True):
            return True                             # off the top of a sheet: the foot of the one before
        step = (SCROLL_SLOW + (SCROLL_FAST - SCROLL_SLOW) * min(1.0, held_for / SCROLL_RAMP_S)) * dt
        before = (self.x, self.y)
        if direction == "up":
            self.y -= step
        elif direction == "down":
            self.y += step
        elif direction == "left":
            self.x -= step
        elif direction == "right":
            self.x += step
        self._clamp()
        return (self.x, self.y) != before

    def page_on(self) -> bool:
        """A screenful on, a little of the last one kept: reading, not scrolling. At the
        foot of a picture wider than the screen, the next column from the top."""
        before = (self.index, self.x, self.y)
        if self.y >= self.scaled.height - H - 1:
            if self.x < self.scaled.width - W:
                self.x, self.y = self.x + W - PAGE_OVERLAP, 0.0
            else:
                self._turn(1)                       # the foot of this sheet: on to the next one
        else:
            self.y += H - PAGE_OVERLAP
        self._clamp()
        return (self.index, self.x, self.y) != before

    def signature(self, clock: float) -> tuple:
        """What a drawn frame depends on."""
        return (id(self.scaled), round(self.x), round(self.y), clock - self.shown_at < HINT_S)


def draw(frame, view: View, font, clock: float) -> list:
    """Put `view` on the frame; returns the boxes that changed."""
    picture = view.scaled
    width, height = min(W, picture.width), min(H, picture.height)
    left, top = round(view.x), round(view.y)
    offset = ((W - width) // 2, (H - height) // 2)
    if offset != (0, 0):
        ImageDraw.Draw(frame).rectangle((0, 0, W, H), fill=BACK)
    frame.paste(picture.crop((left, top, left + width, top + height)), offset)
    pen = ImageDraw.Draw(frame)
    _scrollbars(pen, picture, view)
    if clock - view.shown_at < HINT_S:
        _hint(pen, view, font)
    return [(0, 0, W, H)]


def draw_loading(frame, font) -> None:
    """While a picture is read in: the one slow step, so the screen is not left as it was."""
    pen = ImageDraw.Draw(frame)
    pen.rectangle((0, 0, W, H), fill=BACK)
    text, face = T("開啟中…"), font(40)
    pen.text(((W - face.getlength(text)) / 2, H / 2 - 30), text, font=face, fill=PAPER)


def _scrollbars(pen, picture, view: View) -> None:
    """How far down (and across) the picture we are, while there is more of it."""
    if picture.height > H:
        length = max(50, round(H * H / picture.height))
        at = round((H - length) * view.y / (picture.height - H))
        pen.rectangle((W - 7, 0, W - 1, H), fill=(60, 63, 72))
        pen.rectangle((W - 7, at, W - 1, at + length), fill=(210, 212, 220))
    if picture.width > W:
        length = max(50, round(W * W / picture.width))
        at = round((W - length) * view.x / (picture.width - W))
        pen.rectangle((0, H - 7, W, H - 1), fill=(60, 63, 72))
        pen.rectangle((at, H - 7, at + length, H - 1), fill=(210, 212, 220))


def _hint(pen, view: View, font) -> None:
    """The caption and the keys, for the first few seconds."""
    small = font(24)
    if view.caption:
        text = view.caption.replace("\n", " ")[:60]
        pen.rectangle((0, 0, W, 48), fill=INK)
        pen.text((24, 11), text, font=small, fill=PAPER)
    keys = T("方向鍵 捲動   A 下一頁   X 大小   B 關閉") + "   " + T(view.zoom_name)
    if view.pages > 1:
        keys += f"   {view.index + 1}/{view.pages}"
    pen.rectangle((0, H - 48, W, H), fill=INK)
    pen.text(((W - small.getlength(keys)) / 2, H - 37), keys, font=small, fill=DIM)
