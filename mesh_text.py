"""
Text of messages: decoding, cleaning, and drawing with the ASCII fonts of the device.

The fonts of the firmware only contain ASCII. German umlauts are drawn anyway: base letter plus two dots.
Everything else is replaced by something readable, and only for the display: messages are stored and sent
unchanged as UTF-8, the web interface shows them completely.
"""

import display as disp

_PLAIN = {
    "ß": "ss", "ẞ": "SS", "–": "-", "—": "-", "‐": "-", "‑": "-", "−": "-", "’": "'", "‘": "'", "‚": ",", "´": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‹": "<", "›": ">", "…": "...", "•": "*", "·": "-", "°": " deg",
    "€": "EUR", "£": "GBP", "µ": "u", "μ": "u", "²": "2", "³": "3", "½": "1/2", "¼": "1/4", "¾": "3/4", "×": "x", "÷": "/",
    "±": "+/-", "≈": "~", "≤": "<=", "≥": ">=", "→": "->", "←": "<-", "↑": "^", "↓": "v", "↔": "<->", "§": "Par.", "©": "(c)", "®": "(r)",
    "™": "(tm)", "✓": "(ok)", "✔": "(ok)", "✗": "(x)", "\u00a0": " ", "\u202f": " ", "\u2009": " ",
    "æ": "ae", "Æ": "AE", "ø": "o", "Ø": "O", "œ": "oe", "Œ": "OE", "đ": "d", "ł": "l", "Ł": "L", "ı": "i",
    # the emojis that are common on the mesh
    "👍": "(+1)", "👎": "(-1)", "👋": "(hi)", "🙏": "(thanks)", "👌": "(ok)", "✅": "(ok)", "❌": "(x)", "❤": "<3", "💚": "<3", "💙": "<3",
    "😀": ":D", "😃": ":D", "😄": ":D", "😁": ":D", "😆": ":D", "😂": ":'D", "🤣": ":'D", "😅": ":D", "🙂": ":)", "😊": ":)", "☺": ":)",
    "😉": ";)", "😎": "B)", "😍": "<3", "😘": ":*", "😜": ";P", "😛": ":P", "🙁": ":(", "☹": ":(", "😢": ":'(", "😭": ":'(", "😮": ":O",
    "😱": ":O", "😡": ">:(", "🤔": "(hmm)", "🤷": "(shrug)", "🎉": "(party)", "🔥": "(fire)", "☀": "(sun)", "🌞": "(sun)", "🌧": "(rain)",
    "❄": "(snow)", "⚡": "(flash)", "⚠": "(!)", "📡": "(antenna)", "🏠": "(home)", "🚗": "(car)", "🔋": "(battery)",
}
_BASE = (("AÀÁÂÃÅĀĂĄ", "A"), ("CÇĆČ", "C"), ("DĎ", "D"), ("EÈÉÊËĒĖĘĚ", "E"), ("GĞĢ", "G"), ("IÌÍÎÏĪĮİ", "I"), ("NÑŃŇ", "N"),
         ("OÒÓÔÕŌŐ", "O"), ("RŘ", "R"), ("SŚŠŞȘ", "S"), ("TŤȚŢ", "T"), ("UÙÚÛŪŮŰŲ", "U"), ("YÝŸ", "Y"), ("ZŹŻŽ", "Z"),
         ("aàáâãåāăą", "a"), ("cçćč", "c"), ("dď", "d"), ("eèéêëēėęě", "e"), ("gğģ", "g"), ("iìíîïīį", "i"), ("nñńň", "n"),
         ("oòóôõōő", "o"), ("rř", "r"), ("sśšşș", "s"), ("tťțţ", "t"), ("uùúûūůűų", "u"), ("yýÿ", "y"), ("zźżž", "z"))
for _from, _to in _BASE:
    for _c in _from:
        if ord(_c) > 127:
            _PLAIN[_c] = _to
UMLAUT = {"ä": "a", "ö": "o", "ü": "u", "Ä": "A", "Ö": "O", "Ü": "U"}
_COMBINED = {"a": "ä", "o": "ö", "u": "ü", "A": "Ä", "O": "Ö", "U": "Ü"}

# size in px -> (y of the dots over small letters, over capitals, size of a dot, half the distance between the dots).
# From the glyph tables of the firmware fonts (Montserrat); the small dots are as high as the dot of the "i".
_DOTS = {18: (3, 1, 2, 3), 24: (4, 1, 3, 4), 40: (6, 2, 4, 6)}


def decode(raw):
    """UTF-8 -> str. Long channel messages are cut off by the firmware, sometimes in the middle of a character:
    what is not valid is left out."""
    raw = bytes(raw)
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        pass
    out = []
    i, n = 0, len(raw)
    while i < n:
        b = raw[i]
        size = 1 if b < 0x80 else 2 if 0xC2 <= b < 0xE0 else 3 if 0xE0 <= b < 0xF0 else 4 if 0xF0 <= b < 0xF5 else 0
        part = raw[i:i + size]
        if size and len(part) == size and all(0x80 <= x < 0xC0 for x in part[1:]):
            try:
                out.append(part.decode("utf-8"))
            except UnicodeError:
                pass
            i += size
        else:
            i += 1
    return "".join(out)


def clean(text):
    """A single line without control characters and without characters that reverse the text direction."""
    text = str(text or "")
    for ch in text:
        c = ord(ch)
        if c < 32 or 127 <= c < 160 or c >= 0x200B:
            break
    else:
        return text.strip()
    out = []
    for ch in text.replace("\r\n", "\n"):
        c = ord(ch)
        if c < 32 or 127 <= c < 160 or c in (0x2028, 0x2029):
            out.append(" ")
        elif c in (0x200B, 0x200E, 0x200F, 0xFEFF) or 0x202A <= c <= 0x202E or 0x2060 <= c <= 0x206F or 0xD800 <= c < 0xE000:
            continue
        else:
            out.append(ch)
    return "".join(out).strip()


def shown(text):
    """What the display can draw of a text: ASCII and umlauts."""
    text = str(text or "")
    if len(text.encode()) == len(text):
        return text
    out = []
    for ch in text:
        c = ord(ch)
        if c < 128 or ch in UMLAUT:
            out.append(ch)
        elif ch in _PLAIN:
            out.append(_PLAIN[ch])
        elif c == 0x308:                                     # combining dots, as sent by macOS and iOS
            if out and out[-1] in _COMBINED:
                out[-1] = _COMBINED[out[-1]]
        elif 0x300 <= c < 0x370 or c in (0x200C, 0x200D) or 0xFE00 <= c < 0xFE10 or 0x1F3FB <= c < 0x1F400 or c >= 0xE0000:
            continue                                         # accents and parts of emoji sequences
        elif c >= 0x2190 and not 0x2E80 <= c < 0xFE00:
            if not (out and out[-1] == "(*)"):
                out.append("(*)")                            # some other emoji or symbol
        elif not (out and out[-1] == "?"):
            out.append("?")
    return "".join(out)


def ascii_of(s):
    """The letters of a shown() text without the dots, for measuring and drawing."""
    if len(s.encode()) == len(s):
        return s
    return "".join(UMLAUT.get(ch, ch) for ch in s)


def width(d, s, size="small"):
    return d.text_width(ascii_of(s), size)


def draw(d, s, x, y, color, size="small", bg=disp.BLACK):
    """Draws a shown() text, umlauts included."""
    a = ascii_of(s)
    d.text(a, x, y, color, size=size, bg=bg)
    if a == s:
        return
    px = d._font(size)[0]
    low, cap, dot, half = _DOTS.get(px) or (px // 6, px // 20, max(2, px // 9), px // 6)
    for i, ch in enumerate(s):
        b = UMLAUT.get(ch)
        if b is None:
            continue
        right = d.text_width(a[:i + 1], size)
        mid = x + right - d.text_width(b, size) // 2
        yy = y + (cap if b < "a" else low)
        d.rect(mid - half, yy, dot, dot, color, fill=True)
        d.rect(mid + half - dot + 1, yy, dot, dot, color, fill=True)


def draw_right(d, s, xr, y, color, size="small", bg=disp.BLACK):
    draw(d, s, xr - width(d, s, size), y, color, size, bg)


def fit(d, s, size, max_w):
    """Text shortened to max_w pixels."""
    if width(d, s, size) <= max_w:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if width(d, s[:mid] + "...", size) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + "..."


def tail(d, s, size, max_w):
    """The end of a text that fits into max_w pixels (input line)."""
    s = s[-(max_w // 4):]                       # no letter is narrower on average; measuring long texts takes time
    if width(d, s, size) <= max_w:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi) // 2
        if width(d, s[mid:], size) <= max_w:
            hi = mid
        else:
            lo = mid + 1
    return s[lo:]


def wrap(d, s, size, max_w):
    """Lines not wider than max_w; words that are too long (links) are divided."""
    lines, cur = [], ""
    for word in s.split():
        t = cur + " " + word if cur else word
        if width(d, t, size) <= max_w:
            cur = t
            continue
        if cur:
            lines.append(cur)
        while width(d, word, size) > max_w:
            lo, hi = 1, len(word)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if width(d, word[:mid], size) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            lines.append(word[:lo])
            word = word[lo:]
        cur = word
    if cur or not lines:
        lines.append(cur)
    return lines


def _fold(s):
    """Lower case including umlauts (lower() of MicroPython only knows ASCII)."""
    return s.lower().replace("Ä", "ä").replace("Ö", "ö").replace("Ü", "ü")


def _letter(ch):
    return ch.isalpha() or ch.isdigit() or ch == "_" or 0xC0 <= ord(ch) < 0x250


def contains(text, query):
    return _fold(query) in _fold(text)


def mentions(text, names):
    """Is one of the names addressed? Whole word, upper and lower case do not matter, with or without "@".
    The sender's name in front of a channel message does not count, otherwise every message from
    "Joe Base" would mention "Joe"."""
    i = text.find(": ")
    body = _fold(text[i + 2:] if i >= 0 else text)
    for name in names:
        name = _fold(name.strip())
        if not name:
            continue
        i = body.find(name)
        while i >= 0:
            j = i + len(name)
            if (i == 0 or not _letter(body[i - 1])) and (j >= len(body) or not _letter(body[j])):
                return True
            i = body.find(name, i + 1)
    return False
