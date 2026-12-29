"""Documents laid out on the Brick itself: Markdown or plain text into pages.

Having Muse draw a PNG costs a whole round trip of hers — she has to write code,
run it, and send the picture back — and the owner waits through all of it. The
Brick already has Pillow and the screen's own font, so text that arrives (or that
is already here, like a project note) is typeset in a few milliseconds instead.

A document becomes a `Doc`: the layout is worked out once from the text alone
(cheap, no pictures), then each page is drawn only when it is turned to and the
one before it is let go of. One page is at most PAGE_MAX_H tall, so the Brick
never holds more than about 15 MB of paper at a time. `viewer` shows them.

The Markdown understood here is the part Muse actually writes: headings, lists,
quotes, fenced code, rules, tables, and the inline `**`/`` ` ``/link forms, which
are flattened because the Brick has one typeface and no bold.
"""

from __future__ import annotations

import re

from PIL import Image, ImageDraw

from i18n import T

W = 1024                            # the screen's width: a page is drawn 1:1, so it is sharp at "full width"
MARGIN_X = 56
MARGIN_TOP = 40
MARGIN_BOTTOM = 56
TEXT_W = W - 2 * MARGIN_X
PAGE_MAX_H = 4800                   # 1024x4800 RGB is about 15 MB; one page is held at a time
PAGE_MIN_H = 768                    # the screen: a short document still fills it
MAX_CHARS = 60_000                  # past this the tail is dropped (with a line saying so)
MAX_PAGES = 40                      # a guard: nothing readable is this long

INK = (38, 40, 48)
PAPER = (250, 248, 242)
HEAD = (74, 92, 132)                # a third-level heading, which cannot be bold here
QUOTE = (104, 110, 126)
CODE = (58, 74, 66)
CODE_BG = (236, 238, 232)
RULE = (206, 208, 214)
FOOT = (150, 154, 166)
TABLE_LINE = (198, 202, 210)

# size, colour, the space above and below the block, and how far it is indented
STYLES = {
    "h1": (46, INK, 30, 16, 0),
    "h2": (38, INK, 26, 12, 0),
    "h3": (32, HEAD, 20, 8, 0),
    "body": (30, INK, 0, 14, 0),
    "bullet": (30, INK, 0, 7, 36),
    "quote": (29, QUOTE, 10, 12, 30),
    "code": (25, CODE, 0, 0, 22),       # a run of code lines is one unbroken band; see _items
    "table": (27, INK, 12, 16, 0),
}
TABLE_PAD = 14                      # space each side of a cell's text


def line_height(size: int) -> int:
    return round(size * 1.45)


# -- Reading the text -----------------------------------------------------


def _flatten(text: str) -> str:
    """Inline Markdown, as plain words: the Brick has one typeface, so `**bold**`
    and `` `code` `` cannot be shown as themselves and are better gone than shown
    as punctuation. A link keeps its words and its address."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: T("(圖:{0})").format(m.group(1) or "?"), text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: f"{m.group(1)} ({m.group(2)})", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    return text


_BULLET = re.compile(r"^\s{0,6}([-*+]|\d{1,3}[.)])\s+(.*)$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")


def _cells(line: str) -> list:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def _blocks(text: str) -> list:
    """The text as blocks: (style, payload). A payload is a string, except a table's,
    which is a list of rows of cells, and a rule's, which is None."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    cut = len(text) > MAX_CHARS
    lines = text[:MAX_CHARS].split("\n")
    blocks: list = []
    paragraph: list = []
    table: list = []
    fence = None

    def flush() -> None:
        if paragraph:
            blocks.append(("body", _flatten(" ".join(paragraph))))
            paragraph.clear()
        if table:
            blocks.append(("table", [[_flatten(c) for c in row] for row in table]))
            table.clear()

    for raw in lines:
        line = raw.rstrip()
        if fence is not None:                       # inside a fenced block: kept as it is
            if _FENCE.match(line):
                fence = None
            else:
                blocks.append(("code", line))
            continue
        if _FENCE.match(line):
            flush()
            fence = line.strip()[:3]
            continue
        if not line.strip():
            flush()
            continue
        if "|" in line and (line.strip().startswith("|") or len(_cells(line)) >= 2):
            if _TABLE_SEP.match(line):              # the ---|--- under a table's heading row
                continue
            if not paragraph:                       # a lone "a | b" inside prose is prose
                table.append(_cells(line))
                continue
        if table:
            flush()
        if _RULE.match(line):
            flush()
            blocks.append(("rule", None))
            continue
        head = _HEADING.match(line)
        if head:
            flush()
            level = min(3, len(head.group(1)))
            blocks.append((f"h{level}", _flatten(head.group(2).strip())))
            continue
        bullet = _BULLET.match(line)
        if bullet:
            flush()
            mark = bullet.group(1)
            mark = "・" if mark in ("-", "*", "+") else mark
            blocks.append(("bullet", (mark, _flatten(bullet.group(2).strip()))))
            continue
        if line.lstrip().startswith(">"):
            flush()
            blocks.append(("quote", _flatten(line.lstrip()[1:].strip())))
            continue
        if line.startswith("    ") and not paragraph:
            blocks.append(("code", line[4:]))
            continue
        paragraph.append(line.strip())
    flush()
    if cut:
        blocks.append(("quote", T("(太長了,只排到這裡)")))
    return blocks


# -- Measuring and wrapping -----------------------------------------------


class _Metric:
    """A face's widths, one character at a time and remembered. Kerning is ignored:
    a wrapped line can end a hair short, which no one reading can see, and it keeps
    wrapping 60,000 characters down to one pass over them."""

    def __init__(self, face):
        self.face = face
        self._cache: dict = {}

    def char(self, ch: str) -> float:
        got = self._cache.get(ch)
        if got is None:
            got = self._cache[ch] = self.face.getlength(ch)
        return got

    def width(self, text: str) -> float:
        return sum(self.char(c) for c in text)


_WORD = re.compile(r"[A-Za-z0-9@._/+#'\"&%$=?:;,!~^-]+|\s+|.", re.S)


def _wrap(text: str, metric: _Metric, width: float) -> list:
    """`text` broken to fit `width`. Latin words and numbers stay whole where they
    can; Chinese breaks wherever it has to, as it is set."""
    if not text:
        return [""]
    lines: list = []
    line, used = "", 0.0
    for token in _WORD.findall(text):
        if token.isspace():
            if not line:
                continue
            token = " "
        span = metric.width(token)
        if line and used + span > width:
            lines.append(line.rstrip())
            line, used = "", 0.0
            if token == " ":
                continue
        while span > width and len(token) > 1:      # one word longer than the line (a URL): split it
            keep, kept = "", 0.0
            for ch in token:
                step = metric.char(ch)
                if kept + step > width:
                    break
                keep, kept = keep + ch, kept + step
            lines.append(keep or token[:1])
            token = token[len(keep) or 1:]
            span = metric.width(token)
        line, used = line + token, used + span
    if line.strip() or not lines:
        lines.append(line.rstrip())
    return lines


# -- Laying it out --------------------------------------------------------


def _table_columns(rows: list, metric: _Metric) -> list | None:
    """The width of each column, or None when the table will not fit across the page
    and has to be set as a list instead."""
    count = max(len(row) for row in rows)
    widths = [0.0] * count
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], metric.width(cell))
    total = sum(widths) + 2 * TABLE_PAD * count
    if total <= TEXT_W:
        return [w + 2 * TABLE_PAD for w in widths]
    if count == 2 and widths[0] + 2 * TABLE_PAD < TEXT_W * 0.45:
        # Two columns is usually a name and a value: give the name what it needs and
        # the rest to the value, which wraps.
        first = widths[0] + 2 * TABLE_PAD
        return [first, TEXT_W - first]
    return None


def _items(blocks: list, font) -> list:
    """Blocks as drawable items, each one already wrapped and measured:
    {kind, y-independent fields..., before, height}."""
    metrics: dict = {}

    def metric(size: int) -> _Metric:
        if size not in metrics:
            metrics[size] = _Metric(font(size))
        return metrics[size]

    items: list = []
    for style, payload in blocks:
        if style == "rule":
            items.append({"kind": "rule", "before": 18, "height": 20, "break_ok": True})
            continue
        if style == "table":
            size, fill, before, after, _ = STYLES["table"]
            met = metric(size)
            rows = [row for row in payload if any(c for c in row)]
            if not rows:
                continue
            columns = _table_columns(rows, met)
            if columns is None:                     # too wide: each row becomes "name:value" lines
                head = rows[0]
                for row in rows[1:] or rows:
                    for i, cell in enumerate(row):
                        if not cell:
                            continue
                        name = head[i] if i < len(head) and rows[1:] else ""
                        items.extend(_text_items(f"{name}:{cell}" if name else cell, "bullet", metric, font))
                    items.append({"kind": "space", "before": 0, "height": 10, "break_ok": True})
                continue
            step = line_height(size)
            for index, row in enumerate(rows):
                cells = []
                tallest = 1
                for i, cell in enumerate(row[:len(columns)]):
                    wrapped = _wrap(cell, met, columns[i] - 2 * TABLE_PAD)
                    cells.append(wrapped)
                    tallest = max(tallest, len(wrapped))
                items.append({"kind": "row", "cells": cells, "columns": columns, "size": size,
                              "fill": fill, "step": step, "heading": index == 0,
                              "before": before if index == 0 else 0,
                              "height": tallest * step + (6 if index == 0 else 0) + (after if index == len(rows) - 1 else 0),
                              "break_ok": index > 0})
            continue
        items.extend(_text_items(payload, style, metric, font))
    # A fenced block arrives as one line per item; its grey band is drawn per line, so
    # the space around it belongs to the run, not to each line, or it comes out striped.
    for index, item in enumerate(items):
        if item.get("style") != "code":
            continue
        if index == 0 or items[index - 1].get("style") != "code":
            item["before"] = 12
        if index + 1 >= len(items) or items[index + 1].get("style") != "code":
            item["height"] += 14
    return items


def _text_items(payload, style: str, metric, font) -> list:
    size, fill, before, after, indent = STYLES[style]
    mark = ""
    if style == "bullet":
        mark, payload = payload if isinstance(payload, tuple) else ("・", payload)
    met = metric(size)
    room = TEXT_W - indent
    lines = [payload] if style == "code" else None
    if lines is None:
        lines = _wrap(str(payload), met, room)
    else:                                           # code is not reflowed; a long line is cut
        while met.width(lines[0]) > room and len(lines[0]) > 1:
            lines[0] = lines[0][:-1]
    step = line_height(size)
    out = []
    for index, line in enumerate(lines):
        out.append({"kind": "line", "text": line, "size": size, "fill": fill, "indent": indent,
                    "mark": mark if index == 0 else "", "style": style, "step": step,
                    "before": before if index == 0 else 0,
                    "height": step + (after if index == len(lines) - 1 else 0),
                    # A heading belongs with what follows it, so a page does not end on one.
                    "break_ok": not (style.startswith("h") or (style == "bullet" and index == 0))})
    return out


def _paginate(items: list) -> list:
    """Items cut into pages: a list of (items, height) that each fit PAGE_MAX_H."""
    pages: list = []
    page: list = []
    y = MARGIN_TOP
    for item in items:
        top = y + (item["before"] if page else 0)
        if page and top + item["height"] + MARGIN_BOTTOM > PAGE_MAX_H:
            # Back up over anything that must not be left at the foot of a page.
            keep = len(page)
            while keep > 1 and not page[keep - 1]["break_ok"]:
                keep -= 1
            carried, page = page[keep:], page[:keep]
            pages.append((page, _height(page)))
            if len(pages) >= MAX_PAGES:
                return pages
            page = carried
            y = MARGIN_TOP + sum(it["before"] + it["height"] for it in page) - (page[0]["before"] if page else 0)
            top = y + (item["before"] if page else 0)
        y = top + item["height"]
        page.append(item)
    if page:
        pages.append((page, _height(page)))
    return pages or [([], PAGE_MIN_H)]


def _height(page: list) -> int:
    if not page:
        return PAGE_MIN_H
    total = MARGIN_TOP + sum(it["before"] + it["height"] for it in page) - page[0]["before"] + MARGIN_BOTTOM
    return max(PAGE_MIN_H, min(PAGE_MAX_H, round(total)))


class Doc:
    """A document ready to read: the layout is done, the paper is not. `page(i)`
    draws one and keeps only that one, so a long document costs no more than a
    short one while it is being read."""

    def __init__(self, pages: list, font, title: str = ""):
        self._pages = pages
        self._font = font
        self.title = title
        self._drawn: tuple | None = None            # (index, image): the one page being held

    def __len__(self) -> int:
        return len(self._pages)

    def page(self, index: int) -> Image.Image:
        index = max(0, min(index, len(self._pages) - 1))
        if self._drawn is not None and self._drawn[0] == index:
            return self._drawn[1]
        self._drawn = None                          # let the old page go before the new one is made
        self._drawn = (index, self._draw(index))
        return self._drawn[1]

    def close(self) -> None:
        self._drawn = None

    def _draw(self, index: int) -> Image.Image:
        items, height = self._pages[index]
        sheet = Image.new("RGB", (W, height), PAPER)
        pen = ImageDraw.Draw(sheet)
        faces: dict = {}

        def face(size: int):
            if size not in faces:
                faces[size] = self._font(size)
            return faces[size]

        y = MARGIN_TOP
        for position, item in enumerate(items):
            if position:
                y += item["before"]
            if item["kind"] == "rule":
                pen.rectangle((MARGIN_X, y + 8, W - MARGIN_X, y + 9), fill=RULE)
            elif item["kind"] == "line":
                x = MARGIN_X + item["indent"]
                if item["style"] == "code":
                    pen.rectangle((MARGIN_X, y - 3, W - MARGIN_X, y + item["step"] - 2), fill=CODE_BG)
                elif item["style"] == "quote":
                    pen.rectangle((MARGIN_X + 6, y, MARGIN_X + 10, y + item["step"]), fill=RULE)
                if item["mark"]:
                    pen.text((MARGIN_X + 4, y), item["mark"], font=face(item["size"]), fill=item["fill"])
                if item["text"]:
                    pen.text((x, y), item["text"], font=face(item["size"]), fill=item["fill"])
            elif item["kind"] == "row":
                x = MARGIN_X
                for column, cell in enumerate(item["cells"]):
                    for row_index, line in enumerate(cell):
                        pen.text((x + TABLE_PAD, y + row_index * item["step"]), line,
                                 font=face(item["size"]), fill=item["fill"])
                    x += item["columns"][column]
                if item["heading"]:
                    bottom = y + max(len(c) for c in item["cells"]) * item["step"] + 2
                    pen.rectangle((MARGIN_X, bottom, MARGIN_X + sum(item["columns"]), bottom + 1), fill=TABLE_LINE)
            y += item["height"]
        if len(self._pages) > 1:
            foot = f"{index + 1} / {len(self._pages)}"
            small = face(22)
            pen.text((W - MARGIN_X - small.getlength(foot), height - 34), foot, font=small, fill=FOOT)
        return sheet


def render(text: str, font, title: str = "") -> Doc:
    """Markdown or plain text, laid out. `font` is the office's size->face callable."""
    return Doc(_paginate(_items(_blocks(str(text or "")), font)), font, title)
