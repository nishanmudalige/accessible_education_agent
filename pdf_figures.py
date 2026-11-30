"""Shared PDF text, coordinates, and figure identifiers."""

from functools import lru_cache
from io import BytesIO
import re
import unicodedata

REFERENCE = re.compile(r"\bfig(?:ure)?\.?\s*(\d+(?:\.\d+)+)\b", re.I)
CAPTION = r"^fig(?:ure)?\.?\s*(\d+(?:\.\d+)+)(?:\s*[:–—]\s*|\s+(?=(?-i:[A-ZÀ-Ý]))|\s*$)"


def clean(text):
    text = text.translate(
        str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})
    )
    text = re.sub(r"(?<=[^\W\d_])[-\u00ad]\n(?=[^\W\d_])", "", text)
    return " ".join(unicodedata.normalize("NFC", text.replace("\u00ad", "")).split())


def percent(box, page):
    x, y, right, bottom = box
    return dict(
        x=100 * x / page.width,
        y=100 * y / page.height,
        w=100 * (right - x) / page.width,
        h=100 * (bottom - y) / page.height,
    )


def line_text(line):
    spans = line["spans"]
    main = max(spans, key=lambda s: s["size"])
    parts = []
    for span in spans:
        value = span["text"]
        delta = span["origin"][1] - main["origin"][1]
        if value.strip() and span["size"] < main["size"] * 0.85:
            if delta < -main["size"] * 0.12:
                value = "^(" + value + ")"
            elif delta > main["size"] * 0.08:
                value = "_(" + value + ")"
        parts.append(value)
    return "".join(parts)


# Adobe and TeX names for larger operators and pieces of extensible delimiters.
MATH_GLYPHS = {
    "vextendsingle": "│",
    "vextenddouble": "║",
    "mapsto": "↦",
    "negationslash": "̸",
    "contintegral": "∮",
    "angbracketleft": "⟨",
    "angbracketright": "⟩",
    "parenlefttp": "⎛",
    "parenleftex": "⎜",
    "parenleftbt": "⎝",
    "parenrighttp": "⎞",
    "parenrightex": "⎟",
    "parenrightbt": "⎠",
    "bracelefttp": "⎧",
    "braceleftmid": "⎨",
    "braceleftbt": "⎩",
    "bracerighttp": "⎫",
    "bracerightmid": "⎬",
    "bracerightbt": "⎭",
    "braceex": "⎪",
    "radicalbt": "√",
    "radicalvertex": "│",
    "radicaltp": "┌",
    "bracehtipdownleft": "⏟",
    "bracehtipdownright": "⏟",
    "bracehtipupleft": "⏞",
    "bracehtipupright": "⏞",
}


@lru_cache(maxsize=64)
def cff_charset(data):
    from fontTools.cffLib import CFFFontSet

    font = CFFFontSet()
    font.decompile(BytesIO(data), None)
    return font[font.fontNames[0]].charset


def recovered_glyphs(page, labels):
    from fontTools import agl

    fonts = {
        name.split("+")[-1][:24]: xref
        for xref, ext, _, name, *_ in page.get_fonts()
        if ext == "cff"
    }
    replacements = {}
    for span in page.get_texttrace():
        font = span["font"]
        missing = [ch for ch in span["chars"] if ch[0] == 0xFFFD]
        if not missing or font[:24] not in fonts:
            continue
        charset = cff_charset(page.parent.extract_font(fonts[font[:24]])[3])
        for _, gid, origin, _ in missing:
            if gid >= len(charset):
                continue
            name = charset[gid]
            base = re.sub(r"(?:bigg?|display|text)$", "", name, flags=re.I)
            value = (
                labels.get(font, {}).get(name)
                or MATH_GLYPHS.get(base)
                or agl.toUnicode(base)
            )
            if value:
                replacements[tuple(round(v, 2) for v in origin)] = value
    return replacements


def text_blocks(page, labels):
    blocks = page.get_text("dict", flags=3, sort=True)["blocks"]
    if not any(
        "�" in s["text"] for b in blocks for l in b["lines"] for s in l["spans"]
    ):
        return blocks
    replacements = recovered_glyphs(page, labels)
    raw = page.get_text("rawdict", flags=3, sort=True)["blocks"]
    for b in raw:
        for line in b["lines"]:
            for s in line["spans"]:
                s["text"] = "".join(
                    replacements.get(tuple(round(v, 2) for v in c["origin"]), c["c"])
                    if c["c"] == "�"
                    else c["c"]
                    for c in s.pop("chars")
                )
    return raw


def blocks_for(page, doc, labels=None, by_number=None):
    result = []
    for block in text_blocks(page, labels or {}):
        lines = block.get("lines", [])
        text = clean("\n".join(line_text(line) for line in lines))
        if by_number is not None:
            by_number[block["number"]] = text
        if text:
            result.append(
                dict(
                    id=f"p{len(result)}",
                    doc=doc,
                    page=page.number + 1,
                    text=text,
                    label=page.get_label() or str(page.number + 1),
                    rects=[percent(line["bbox"], page.rect) for line in lines],
                )
            )
    return result
