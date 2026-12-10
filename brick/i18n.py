"""The Brick's own words in the owner's language.

The office and the message screen are written in Traditional Chinese. For
another language each text is looked up, just before it is drawn, in
lang/<code>.json: {the Chinese text: its translation}. A text with changing
parts is stored as a template ("把做完的 {0} 件歸檔") and matched as one; the parts
are put back in, translated themselves when they are texts of the Brick's
(a furniture's name, say). What is not the Brick's own text (what Niki says, a
file's title) matches nothing and is drawn as it is.

The texts call the owner's Muse "Niki" ("NIKI" where they ask her for
something): a stand-in. What is drawn carries the name the owner gave their
own Muse (set_name), put in after the text is translated.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

LANG_DIR = Path(__file__).resolve().parent / "lang"
SOURCE = "zh-TW"                        # what the code is written in

language = SOURCE
STAND_IN = "Niki"                       # what the texts call the owner's Muse
muse_name = STAND_IN
_exact: dict = {}
_templates: list = []                   # (compiled pattern, translation), the most specific first
_done: dict = {}                        # texts already looked up
_HOLE = re.compile(r"\{(\d+)\}")


def set_language(code: str) -> None:
    """Load a language's texts; with the source language nothing is looked up."""
    global language, _exact, _templates, _done
    language, _exact, _templates, _done = code, {}, [], {}
    if code == SOURCE:
        return
    try:
        table = json.loads((LANG_DIR / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    found = []
    for source, shown in table.items():
        if not isinstance(shown, str) or not shown:
            continue
        holes = _HOLE.findall(source)
        if not holes:
            _exact[source] = shown.replace("{{", "{").replace("}}", "}")
            continue
        fixed = _HOLE.sub("", source).replace("{{", "{").replace("}}", "}")
        if not fixed.strip(" :,。、()「」【】…:,()/|·-"):     # "{0}:{1}" would match anything
            continue
        pattern, last = "", 0
        for hole in _HOLE.finditer(source):
            pattern += re.escape(source[last:hole.start()].replace("{{", "{").replace("}}", "}"))
            pattern += f"(?P<h{hole.group(1)}>.*?)"       # (a part may be empty: an optional closing sentence)
            last = hole.end()
        pattern += re.escape(source[last:].replace("{{", "{").replace("}}", "}"))
        try:
            found.append((len(fixed), re.compile(pattern, re.S), shown))
        except re.error:
            pass
    _templates = [(pattern, shown) for _, pattern, shown in sorted(found, key=lambda t: -t[0])]


def set_name(name: str) -> None:
    """The name of the owner's Muse, shown wherever the texts say Niki."""
    global muse_name
    name = " ".join(str(name or "").split())[:24] or STAND_IN
    if name != muse_name:
        muse_name = name
        _done.clear()


def named(text):
    """The text with the stand-in name replaced by the Muse's own."""
    if muse_name == STAND_IN or not isinstance(text, str) or "iki" not in text.lower():
        return text
    return text.replace("NIKI", muse_name.upper()).replace(STAND_IN, muse_name)


def T(text):
    """The text in the owner's language (itself, when it is not one of the Brick's own),
    naming the owner's Muse."""
    if not isinstance(text, str) or not text:
        return text
    if language == SOURCE:
        return named(text)
    known = _done.get(text)
    if known is not None:
        return known
    shown = named(_lookup(text, 0))
    if len(_done) > 4000:
        _done.clear()
    _done[text] = shown
    return shown


def _lookup(text: str, depth: int) -> str:
    if text in _exact:
        return _exact[text]
    stripped = text.strip()
    if stripped != text and stripped in _exact:
        return text.replace(stripped, _exact[stripped])
    if depth > 2 or len(text) > 600 or not _has_source_script(text):
        return text
    # Several templates may fit ("檔案櫃:{0}" and "{0}:按 A" both fit "檔案櫃:按 A"):
    # each is tried, and the one that leaves the least untranslated wins.
    best, left = None, None
    for pattern, shown in _templates:
        match = pattern.fullmatch(text)
        if not match:
            continue
        parts = {int(name[1:]): _lookup(value, depth + 1) for name, value in match.groupdict().items()}
        try:
            out = _HOLE.sub(lambda hole: parts.get(int(hole.group(1)), ""), shown).replace("{{", "{").replace("}}", "}")
        except (ValueError, KeyError):
            continue
        # what is still in the source script, not counting what the holes held to begin with
        rest = sum(_count(part) for part in parts.values())
        if best is None or rest < left:
            best, left = out, rest
            if rest == 0:
                break
    if best is not None and left == 0:
        return best
    # Texts put together on the screen: lines, hints in a row, and "title:stage"
    # over a clone. Only short ones are taken apart at a colon, and nothing at a
    # comma: what Niki writes must come through untouched.
    marks = ["\n", "   "] + ([":"] if len(text) <= 40 and text.count(":") == 1 else [])
    for mark in marks:
        if mark not in text:
            continue
        pieces = [_lookup(piece, depth + 1) if piece.strip() else piece for piece in text.split(mark)]
        if pieces == text.split(mark):
            continue
        joined = _JOIN.get((language, mark), mark).join(pieces)
        if best is None or _count(joined) < _count(best):
            best = joined
    if (best is None or _count(best)) and len(text) <= 60:
        # A heading put together from the Brick's own words and a name: 【專案:摘要】, 【標題】(待辦).
        pieces = _BRACKETS.split(text)
        shown = [_exact.get(piece, piece) for piece in pieces]
        if shown != pieces:
            joined = "".join(shown)
            if best is None or _count(joined) < _count(best):
                best = joined
    return best if best is not None else text


_BRACKETS = re.compile(r"([【】()()「」::])")
_JOIN = {("en", ":"): ": ", ("ko", ":"): ": "}


def _count(text: str) -> int:
    return sum(1 for c in text if "一" <= c <= "鿿")


def _has_source_script(text: str) -> bool:
    return any("一" <= c <= "鿿" for c in text)
