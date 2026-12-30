"""
Drawing helpers for the pages (system and application), Tab5 1280x720.

Everything is drawn directly on the display (display.py). So that values do not flicker when they are
refreshed, the helpers only clear the space they write again at once, and draw text with a background
colour (bg). Every page draws as a generator and hands over with "yield" after some calls
(screens.draw_gen).

Colours always by their names from display.py (FG, FG_DIM, ACCENT, UP, AMBER, ALERT_RED ...):
the colour scheme of the page System maps them to the selected colours.
"""

import display as disp

LINE = 40          # line spacing for kv() with the font "small" (24 px)


_FU = {}                     # format -> {unit: format with unit}: one format() instead of three strings


def f(x, fmt="{:.1f}", unit=""):
    """Format a number; None -> "--"."""
    if x is None:
        return "--"
    if unit:
        fu = _FU.get(fmt)
        fu = fu.get(unit) if fu is not None else None
        if fu is None:
            if len(_FU) > 32:
                _FU.clear()
            fu = _FU.setdefault(fmt, {})[unit] = fmt + " " + unit.replace("{", "{{").replace("}", "}}")
    else:
        fu = fmt
    try:
        return fu.format(x)
    except Exception:
        return str(x) + (" " + unit if unit else "")


_INK_CACHE = {}


def ink(fill):
    """Text on a coloured area: black (INK) on light areas, otherwise the
    background colour of the scheme (in the light scheme neutral chips are dark)."""
    bk = disp.themed(disp.BLACK)               # two levels instead of a tuple as key (no memory per call)
    m = _INK_CACHE.get(bk)
    if m is None:
        if len(_INK_CACHE) > 4:
            _INK_CACHE.clear()
        m = _INK_CACHE[bk] = {}
    c = m.get(fill)
    if c is None:
        c = disp.INK if disp.contrast(disp.themed(fill), 0x000000) >= 4.5 else disp.BLACK
        if len(m) > 32:
            m.clear()
        m[fill] = c
    return c


def chip(d, xr, y, text, color, size="small"):
    """State chip, right-aligned to xr. -> left edge."""
    w = d.text_width(text, size) + 28
    h = d.line_height(size) + 8
    d.round_rect(xr - w, y, xr, y + h, h // 2, color)
    d.text_centered(text, xr - w // 2, y + 5, ink(color), size=size, bg=color)
    return xr - w


def header(d, y0, title, chip_text=None, chip_color=None):
    """Page title (accent colour) with an optional chip on the right and a line. -> y below the line."""
    d.clear_rect(0, y0, d.WIDTH, 70)
    d.text(title.upper(), 40, y0 + 16, disp.ACCENT, size="medium", bg=disp.BLACK)
    if chip_text:
        chip(d, d.WIDTH - 40, y0 + 18, chip_text, chip_color or disp.FG_FAINT)
    d.hline(32, y0 + 68, d.WIDTH - 64, disp.ACCENT_DIM)
    return y0 + 90


def header_steps(d, y0, title):
    """header() in three steps (area | title | line): in one go ~20 ms on the Tab5, the first
    time after the start (loading fonts) up to 43 ms."""
    d.clear_rect(0, y0, d.WIDTH, 70)
    yield
    d.text(title.upper(), 40, y0 + 16, disp.ACCENT, size="medium", bg=disp.BLACK)
    yield
    d.hline(32, y0 + 68, d.WIDTH - 64, disp.ACCENT_DIM)
    yield


def kv(d, x, y, label, value, w=560, color=None, size="small", bg=disp.BLACK):
    """Label on the left (dimmed), value right-aligned. The value is replaced in place:
    only the space left of the new value is cleared, the value itself is drawn with its background."""
    value = str(value)
    d.text(label, x, y, disp.FG_DIM, size=size, bg=bg)
    vw = d.text_width(value, size)
    lw = d.text_width(label, size) + 16
    gap = w - lw - vw
    if gap > 0:
        d.clear_rect(x + lw, y, gap, d.line_height(size), bg)
    d.text_right(value, x + w, y, color or disp.FG, size=size, bg=bg)


def bar(d, x, y, w, h, pct, color, frame=True):
    pct = 0.0 if pct is None else max(0.0, min(100.0, pct))
    if frame:
        d.rect(x, y, w, h, disp.FG_FAINT)
    fw = int((w - 2) * pct / 100.0)
    if fw > 0:
        d.rect(x + 1, y + 1, fw, h - 2, color, fill=True)
    if fw < w - 2:
        d.rect(x + 1 + fw, y + 1, w - 2 - fw, h - 2, disp.BLACK, fill=True)


def button(d, box, label, color=None, active=False, size="medium"):
    """Touch button: box = (x, y, w, h). active = filled (e.g. switched on)."""
    x, y, w, h = box
    col = color or disp.ACCENT
    if active:
        d.round_rect(x, y, x + w, y + h, 14, col)
        d.text_middle(label, x + w // 2, y + h // 2, ink(col), size=size)
    else:
        d.round_rect(x, y, x + w, y + h, 14, disp.FG_FAINT)
        d.round_rect(x + 3, y + 3, x + w - 3, y + h - 3, 12, disp.BLACK)
        d.text_middle(label, x + w // 2, y + h // 2, col, size=size)


def hit(box, x, y, pad=10):
    """Is the touch point (x, y) in the button? pad = some margin for thick fingers."""
    bx, by, bw, bh = box
    return bx - pad <= x < bx + bw + pad and by - pad <= y < by + bh + pad


# ---------------------------------------------------------------------
# Tiles and texts (clock page)
# ---------------------------------------------------------------------
CARD = 0x1A1C20           # area of a tile
CARD_LINE = 0x2A2D33
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_TAB_CACHE = {}


def tab_widths(d, s, size):
    key = d._px(size)
    m = _TAB_CACHE.get(key)
    if m is None:
        m = (max(d.text_width(c, size) for c in "0123456789"), {})
        _TAB_CACHE[key] = m
    cell, other = m
    out = []
    for ch in s:
        if "0" <= ch <= "9":
            out.append(cell)
        else:
            w = other.get(ch)
            if w is None:
                w = other[ch] = d.text_width(ch, size)
            out.append(w)
    return out


def _tab_w(m, d, ch, size):
    """Width of a character in fixed boxes (digits: the widest digit)."""
    if "0" <= ch <= "9":
        return m[0]
    w = m[1].get(ch)
    if w is None:
        w = m[1][ch] = d.text_width(ch, size)
    return w


def _tab_m(d, size):
    key = d._px(size)
    m = _TAB_CACHE.get(key)
    if m is None:
        m = (max(d.text_width(c, size) for c in "0123456789"), {})
        _TAB_CACHE[key] = m
    return m


def tab_sum(d, s, size):
    """Sum of _tab_widths without a list (the clock calculates it every second)."""
    m = _tab_m(d, size)
    t = 0
    for ch in s:
        t += _tab_w(m, d, ch, size)
    return t


def draw_tabular(d, s, cx, y, color, size, bg=None, clear_h=None):
    """Digits in fixed boxes (as wide as the widest digit): the time stands in the middle
    and does not move when the second changes. With a background colour -> overwrites without flicker.
    clear_h: height of the cleared box (default: font size; the font itself is lower)."""
    m = _tab_m(d, size)
    x = cx - tab_sum(d, s, size) // 2
    bg = disp.BLACK if bg is None else bg
    px = clear_h or d._px(size)
    for ch in s:
        w = _tab_w(m, d, ch, size)
        d.clear_rect(x, y, w, px, bg)
        d.text_centered(ch, x + w // 2, y, color, size=size, bg=bg)
        x += w


def wrap(d, text, size, max_w, max_lines):
    """Text in lines <= max_w; the last one shortened with '...'."""
    words = str(text or "").split()
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w) if cur else w
        if d.text_width(t, size) <= max_w:
            cur = t
            continue
        if cur:
            lines.append(cur)
        cur = w
        if len(lines) >= max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and d.text_width(last + "...", size) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines


def fit(d, s, size, max_w):
    s = str(s or "")
    if d.text_width(s, size) <= max_w:
        return s
    while s and d.text_width(s + "...", size) > max_w:
        s = s[:-1]
    return s + "..."
