"""
Drawing layer for the display of the Tab5 (1280x720 landscape or 720x1280 upright, M5.Lcd / M5GFX, UIFlow2).

Methods: clear, clear_rect, rect, hline, vline, line, circle_fill, arc, round_rect, pixel,
  text, text_centered, text_right, text_middle, text_width, fit_size, line_height, show

Everything is drawn DIRECTLY on the display: pushing a full-screen canvas (1280x720x16 bit) takes 51 ms
(measured, UIFlow2 2.5.6) and would break the 20 ms rule. Drawing directly takes: filling a tile of
300x200 1.6 ms, a 40 px text 3 ms, filling the whole screen 32 ms -> clear() only in strips
(screens.draw_gen), values are overwritten in place with their background colour (no flicker). LVGL is
much slower on the Tab5 (48 labels 345 ms) and is not used.

Colour scheme: config["display"]["theme"], themed().

Fonts: DejaVu 9/12/18/24/40/56/72 px of the firmware (ASCII only, texts on the device are English).
Sizes above 72 px (clock) are scaled up with setTextSize.
"""

import M5
from M5 import Lcd

BLACK = 0x000000
WHITE = 0xFFFFFF
RED = 0xFF5555
GREEN = 0x7FAE7A
BLUE = 0x3D7FFF
CYAN = 0x07FFFF
YELLOW = 0xFFFF00

# Colour palette (muted brass/gold as accent colour)
FG = 0xEEF0F2
FG_DIM = 0x8B8F96
FG_FAINT = 0x52555B
ACCENT = 0xC9A15A
ACCENT_DIM = 0x7D6738
UP = 0x7FAE7A
DOWN = 0xB96A5A
AMBER = 0xF5B942
ALERT_RED = 0xFF5555
# Text on coloured areas: always stays
# dark, whatever the colour scheme -- BLACK however means "background" and is recoloured
INK = 0x010101
# Area of the buttons in the navigation at the bottom; colour role "button"
BUTTON = 0x1C1E22

SIZES = {"tiny": 18, "small": 24, "medium": 40, "large": 72, "huge": 144}
# available font sizes (largest first); resolved in Display.__init__
_FONT_NAMES = ((72, "DejaVu72"), (56, "DejaVu56"), (40, "DejaVu40"), (24, "DejaVu24"),
               (18, "DejaVu18"), (12, "DejaVu12"), (9, "DejaVu9"))
SIZE_STEPS = (72, 56, 40, 24, 18, 12)


def _split(c):
    return ((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF)


def _join(r, g, b):
    return (int(round(r)) << 16) | (int(round(g)) << 8) | int(round(b))


def mix(a, b, t):
    """Colour between a (t=0) and b (t=1)."""
    t = min(1.0, max(0.0, t))
    ra, ga, ba = _split(a)
    rb, gb, bb = _split(b)
    return _join(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def _lum(c):
    r, g, b = _split(c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """Contrast ratio according to WCAG (1 ... 21)."""
    def rel(c):
        out = 0.0
        for v, w in zip(_split(c), (0.2126, 0.7152, 0.0722)):
            v /= 255.0
            out += w * (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return out
    la, lb = rel(a), rel(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


# ---------------------------------------------------------------------
# Farbschema
# ---------------------------------------------------------------------
THEME_ROLES = ("background", "text", "text_dim", "text_faint", "accent", "good", "warning", "alarm", "button")
# Roles that may stay empty (= mixed automatically from background and text)
AUTO_ROLES = ("text_dim", "text_faint", "button")
# Standard = the fixed palette above; text_dim/text_faint empty = mixed from background and text
THEME_PRESETS = {
    "standard": {"background": "#000000", "text": "#EEF0F2", "text_dim": "#8B8F96", "text_faint": "#52555B",
                 "accent": "#C9A15A", "good": "#7FAE7A", "warning": "#F5B942", "alarm": "#FF5555",
                 "button": "#1C1E22"},
    "light":    {"background": "#F4F3EF", "text": "#16171A", "text_dim": "", "text_faint": "",
                 "accent": "#8A5A12", "good": "#2E7D32", "warning": "#B26A00", "alarm": "#C62828"},
    "night":    {"background": "#0A1424", "text": "#E3ECF7", "text_dim": "", "text_faint": "",
                 "accent": "#6FA8E8", "good": "#5CC48A", "warning": "#F2B544", "alarm": "#FF6B6B"},
    "terminal": {"background": "#000000", "text": "#B8F5C0", "text_dim": "", "text_faint": "",
                 "accent": "#3DDC84", "good": "#3DDC84", "warning": "#E5D14A", "alarm": "#FF5C5C"},
    "contrast": {"background": "#000000", "text": "#FFFFFF", "text_dim": "#C8C8C8", "text_faint": "#8A8A8A",
                 "accent": "#FFD400", "good": "#00E676", "warning": "#FFB300", "alarm": "#FF3B3B"},
    # Gesamtvorlage (~/docker/gesamt-vorlage, oxinon.css + components.css, Dunkelmodus): --bg, --text, --muted,
    # --d-gray, --accent (--blue-300 of the brand colours), --ok/--warn/--error, --soft-surface
    "oxinon":   {"background": "#161616", "text": "#F0F0F0", "text_dim": "#8C9099", "text_faint": "#5A636E",
                 "accent": "#8AB5E3", "good": "#22C55E", "warning": "#F59E0B", "alarm": "#EF4444",
                 "button": "#2A2A2A"},
}
# Share of the text colour in dimmed/faint text in the standard scheme (on black)
_T_DIM = 0x8B / 0xEE
_T_FAINT = 0x52 / 0xEE
_T_BUTTON = 0x1C / 0xEE         # Button area: just above the background
_DEFAULT_ROLE = {BLACK: "background", WHITE: "text", FG: "text", FG_DIM: "text_dim", FG_FAINT: "text_faint",
                 ACCENT: "accent", BUTTON: "button", UP: "good", 0x3FB950: "good", AMBER: "warning", ALERT_RED: "alarm"}
_THEME = {"key": None, "map": None, "bg": BLACK, "cache": {}}


def parse_color(v):
    """'#RRGGBB' / 'RRGGBB' / '#RGB' / number -> int or None."""
    if isinstance(v, int) and not isinstance(v, bool):
        return v & 0xFFFFFF
    s = str(v or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return None
    try:
        return int(s, 16)
    except ValueError:
        return None


def resolve_theme(theme):
    """config["display"]["theme"] -> {role: int} (missing roles from the preset, dimmed texts mixed)."""
    theme = theme if isinstance(theme, dict) else {}
    base = THEME_PRESETS.get(theme.get("preset") or "standard") or THEME_PRESETS["standard"]
    out = {}
    custom = theme.get("preset") == "custom"
    for role in THEME_ROLES:
        c = parse_color(theme.get(role)) if custom else None
        if c is None and not (custom and role in AUTO_ROLES):
            c = parse_color(base.get(role))      # own dimmed texts empty = automatic
        out[role] = c
    bg, fg = out["background"], out["text"]
    if out["text_dim"] is None:
        out["text_dim"] = mix(bg, fg, _T_DIM)
    if out["text_faint"] is None:
        out["text_faint"] = mix(bg, fg, _T_FAINT)
    if out["button"] is None:
        out["button"] = mix(bg, fg, _T_BUTTON)
    return out


def set_theme(theme):
    """Set the colour scheme (used from the next drawing on). -> True if it has changed."""
    # fast path (the display loop checks every 100 ms): setting unchanged -> nothing to calculate
    raw = tuple(sorted(theme.items())) if isinstance(theme, dict) else None
    if raw == _THEME.get("raw") and _THEME["key"] is not None:
        return False
    _THEME["raw"] = raw
    r = resolve_theme(theme)
    key = tuple(r[k] for k in THEME_ROLES)
    if key == _THEME["key"]:
        return False
    std = resolve_theme({"preset": "standard"})
    _THEME["key"] = key
    _THEME["map"] = None if r == std else r
    _THEME["bg"] = r["background"]
    _THEME["cache"] = {}
    _GAMMA["cache"] = {}
    return True


# ---------------------------------------------------------------------
# Colour correction (gamma) for the panel
# ---------------------------------------------------------------------
# Newer CoreS3 have an ILI9342E panel. With the UIFlow2 firmware (M5GFX) it shows dark and saturated colours much
# too bright / washed out (dark blue looks grey, gradients jump to nearly full at small values).
# Compensation: before drawing every colour, per channel  v' = 255 * (v/255) ** gamma  (gamma 1.0 = off).
# Setting: config["display"]["gamma"] = "auto" (ILI9342E -> GAMMA_E, otherwise 1.0) or a number.
GAMMA_E = 2.2
_GAMMA = {"g": 1.0, "lut": None, "cache": {}}


def set_gamma(setting, panel=None):
    """-> True if the correction has changed."""
    if setting in (None, "auto"):
        g = GAMMA_E if panel == "ILI9342E" else 1.0
    else:
        try:
            g = max(0.5, min(4.0, float(setting)))
        except (TypeError, ValueError):
            g = 1.0
    if abs(g - _GAMMA["g"]) < 1e-6 and (_GAMMA["lut"] is not None or g == 1.0):
        return False
    _GAMMA["g"] = g
    _GAMMA["cache"] = {}
    if abs(g - 1.0) < 1e-6:
        _GAMMA["lut"] = None
        return True
    lut = bytearray(256)
    for v in range(1, 256):
        # A channel that was not 0 stays visible: at least the smallest step of RGB565 (8)
        lut[v] = max(8, min(255, int(255 * (v / 255.0) ** g + 0.5)))
    _GAMMA["lut"] = lut
    return True


def gamma():
    return _GAMMA["g"]


def themed(c):
    """Colour in the selected scheme, with the colour correction of the panel (int, RGB888)."""
    lut = _GAMMA["lut"]
    if lut is None:
        return _schemed(c)
    hit = _GAMMA["cache"].get(c)
    if hit is not None:
        return hit
    r, g, b = _split(_schemed(c))
    out = (lut[r] << 16) | (lut[g] << 8) | lut[b]
    _GAMMA["cache"][c] = out
    return out


def _schemed(c):
    """Standard colour -> colour in the selected scheme (int)."""
    t = _THEME["map"]
    if t is None:
        return c
    hit = _THEME["cache"].get(c)
    if hit is not None:
        return hit
    if c == INK:
        _THEME["cache"][c] = 0x000000
        return 0x000000
    role = _DEFAULT_ROLE.get(c)
    if role is not None:
        out = t[role]
    elif c in (RED,):
        out = t["alarm"]
    elif c == ACCENT_DIM:
        out = mix(t["background"], t["accent"], 0.62)
    else:
        r, g, b = _split(c)
        if max(r, g, b) - min(r, g, b) <= 24:
            # Grey (line, frame, tile): same distance between background and text as in the standard scheme
            out = mix(t["background"], t["text"], _lum(c) / _lum(FG))
        else:
            # Sensor/chart colour: stays, only on a background that is too similar (e.g. cyan on light)
            # darken/lighten towards the text colour until it is readable
            out, k = c, 0.0
            while contrast(out, t["background"]) < 3.0 and k < 0.75:
                k += 0.15
                out = mix(c, t["text"], k)
    _THEME["cache"][c] = out
    return out


class Display:
    portrait = False
    rotation = 90

    def __init__(self, use_canvas=False, rotation="auto"):
        M5.begin()
        # Rotation of the picture in steps of 90 degrees (M5GFX: every step +90 degrees clockwise).
        # "auto": hal.auto_rotation() -> Tab5: 3 = landscape.
        # Settings -> Display -> "Rotate picture" overrides this.
        self.auto = rotation in (None, "auto")       # may follow the position of the device (posture.py)
        self.panel = None
        auto_rot = 1
        try:
            import hal
            auto_rot, self.panel = hal.auto_rotation()
        except Exception as e:
            print("panel detection:", e)
        if rotation in (None, "auto"):
            rotation = auto_rot
            print("Display: panel {}, rotation {}".format(self.panel, rotation))
        try:
            rotation = int(rotation) % 4
        except (TypeError, ValueError):
            rotation = 3
        self.lcd = Lcd
        self._rotate(rotation)
        # Resolve font objects only after M5.begin() (drawString crashes before)
        self._fonts = []
        for px, name in _FONT_NAMES:
            f = getattr(Lcd.FONTS, name, None)
            if f is not None:
                self._fonts.append((px, f))
        if not self._fonts:
            raise RuntimeError("no fonts in M5.Lcd.FONTS")
        self.canvas = None
        if use_canvas:
            try:
                self.canvas = Lcd.newCanvas(self.WIDTH, self.HEIGHT, 16, True)
            except Exception as e:
                print("No canvas (drawing directly):", e)
                self.canvas = None
        self.target = self.canvas if self.canvas is not None else Lcd
        self._scale = 1
        self._fcache = {}       # size -> (px, font); avoids a tuple per text
        self._lhcache = {}      # size -> line height (avoids floating point per call)

    def _rotate(self, rotation):
        self.lcd.setRotation(rotation)
        self.rotation = rotation * 90
        self.WIDTH = self.lcd.width()
        self.HEIGHT = self.lcd.height()
        self.portrait = self.HEIGHT > self.WIDTH

    def turn(self, portrait):
        """Upright or landscape. The page has to be drawn completely afterwards, after screens.arrange()."""
        import hal
        self._rotate(hal.ROTATION_PORTRAIT if portrait else hal.ROTATION_LANDSCAPE)

    # -- Ausgabe -------------------------------------------------------------
    def show(self):
        """Push the finished picture to the display (only needed with a canvas).
        When drawing directly (direct()), the canvas must NOT be pushed over the
        picture, otherwise it covers it in black."""
        if self.canvas is not None and self.target is self.canvas:
            try:
                self.canvas.push(0, 0)
            except Exception as e:
                print("canvas push failed, drawing directly from now on:", e)
                self.canvas = None
                self.target = Lcd

    def direct(self):
        """From now on draw directly on the display (flickers when the whole screen is rebuilt)."""
        self.target = Lcd

    def buffered(self):
        self.target = self.canvas if self.canvas is not None else Lcd

    # -- Grundformen -----------------------------------------------------
    def clear(self, color=BLACK):
        """Whole screen (32 ms!) -- only at the start; otherwise clear_rect in strips."""
        self.target.fillScreen(themed(color))

    def clear_rect(self, x, y, w, h, color=BLACK):
        self.rect(x, y, w, h, color, fill=True)

    def rect(self, x, y, w, h, color, fill=False):
        if w <= 0 or h <= 0:
            return
        if fill:
            self.target.fillRect(int(x), int(y), int(w), int(h), themed(color))
        else:
            self.target.drawRect(int(x), int(y), int(w), int(h), themed(color))

    def hline(self, x, y, w, color):
        self.target.drawLine(int(x), int(y), int(x + w), int(y), themed(color))

    def vline(self, x, y, h, color):
        self.target.drawLine(int(x), int(y), int(x), int(y + h), themed(color))

    def line(self, x0, y0, x1, y1, color):
        self.target.drawLine(int(x0), int(y0), int(x1), int(y1), themed(color))

    def circle_fill(self, cx, cy, r, color):
        self.target.fillCircle(int(cx), int(cy), int(r), themed(color))

    def arc(self, cx, cy, r_in, r_out, a0, a1, color):
        """Piece of a ring from angle a0 to a1 (degrees, 0 = right, clockwise).
        Uses fillArc of the firmware; without it lines are drawn."""
        if a1 <= a0:
            return
        if a1 > 360:
            if a0 < 360:
                self.arc(cx, cy, r_in, r_out, a0, 360, color)
                self.arc(cx, cy, r_in, r_out, 0, a1 - 360, color)
            else:
                self.arc(cx, cy, r_in, r_out, a0 - 360, a1 - 360, color)
            return
        try:
            self.target.fillArc(int(cx), int(cy), int(r_in), int(r_out), a0, a1, themed(color))
            return
        except Exception:
            pass
        import math
        a = float(a0)
        while a <= a1:
            c = math.cos(math.radians(a))
            s = math.sin(math.radians(a))
            self.target.drawLine(int(cx + r_in * c), int(cy + r_in * s),
                                 int(cx + r_out * c), int(cy + r_out * s), themed(color))
            a += 0.5

    def triangle(self, x0, y0, x1, y1, x2, y2, color):
        """Filled triangle (flash in the battery symbol of the status bar)."""
        try:
            self.target.fillTriangle(int(x0), int(y0), int(x1), int(y1), int(x2), int(y2), themed(color))
        except Exception:
            self.line(x0, y0, x1, y1, color)

    def round_rect(self, x0, y0, x1, y1, r, color):
        """Filled rectangle with round corners from (x0, y0) to (x1, y1)."""
        x0, y0, w, h = int(x0), int(y0), int(x1 - x0 + 1), int(y1 - y0 + 1)
        if w <= 0 or h <= 0:
            return
        c = themed(color)
        try:
            self.target.fillRoundRect(x0, y0, w, h, int(min(r, w // 2, h // 2)), c)
        except Exception:
            self.target.fillRect(x0, y0, w, h, c)

    def round_frame(self, x0, y0, x1, y1, r, color, t=2):
        """Only the frame (t px) of a rectangle with round corners -- does not fill the whole area."""
        x0, y0, w, h = int(x0), int(y0), int(x1 - x0 + 1), int(y1 - y0 + 1)
        if w <= 2 * t or h <= 2 * t:
            return
        c = themed(color)
        for i in range(t):
            try:
                self.target.drawRoundRect(x0 + i, y0 + i, w - 2 * i, h - 2 * i, int(max(1, min(r - i, w // 2, h // 2))), c)
            except Exception:
                self.target.drawRect(x0 + i, y0 + i, w - 2 * i, h - 2 * i, c)

    def pixel(self, x, y, color):
        self.target.drawPixel(int(x), int(y), themed(color))

    # -- Text ------------------------------------------------------------
    def _px(self, size):
        return size if isinstance(size, int) else SIZES.get(size, 12)

    def _font(self, size):
        """-> (px, font object): largest available font <= requested size
        (above the largest: a multiple of it, see _scale_for). Cached: no memory per text."""
        hit = self._fcache.get(size)
        if hit is None:
            hit = self._fcache[size] = self._font_find(size)
        return hit

    def _font_find(self, size):
        px = self._px(size)
        top = self._fonts[0]
        if px >= 2 * top[0]:
            return px // top[0] * top[0], top[1]
        for e in self._fonts:
            if e[0] <= px:
                return e
        return self._fonts[-1]

    def _scale_for(self, size):
        """Magnification (setTextSize) for fonts above 72 px, otherwise 1."""
        n = self._px(size) // self._fonts[0][0]
        n = n if n >= 2 else 1
        if n != self._scale:
            try:
                self.target.setTextSize(n)
            except Exception:
                n = 1
            self._scale = n
        return n

    def line_height(self, size):
        """Line height of a font size (px * 1.16 + 2)."""
        h = self._lhcache.get(size)
        if h is None:
            h = self._lhcache[size] = int(self._font(size)[0] * 1.16 + 0.5) + 2
        return h

    def text_width(self, s, size="small"):
        """Width of s in pixels in the font `size`.
        UIFlow2 measures with the font set by setFont() (a second
        parameter is ignored), so the font is set first."""
        f = self._font(size)[1]
        self._scale_for(size)
        t = self.target
        try:
            t.setFont(f)
            return int(t.textWidth(str(s)))
        except Exception:
            pass
        t = self.lcd
        try:
            t.setFont(f)
            return int(t.textWidth(str(s)))
        except Exception:
            pass
        return int(len(str(s)) * self._font(size)[0] * 0.6)

    def fit_size(self, s, size, max_w):
        """Largest font <= size in which s fits into max_w pixels."""
        px = self._px(size)
        for step in SIZE_STEPS:
            if step <= px and self.text_width(s, step) <= max_w:
                return step
        return SIZE_STEPS[-1]

    def _color(self, color, bg):
        t = self.target
        color = themed(color)
        bg = None if bg is None else themed(bg)
        if bg is not None:
            t.setTextColor(color, bg)
            return
        # Transparent background: foreground = background colour. NOT setTextColor(color) -- UIFlow2 then sets
        # the background to 0 (black), and every number stood in a black box as soon as the
        # background of the screen (colour scheme) was not black.
        t.setTextColor(color, color)

    def text(self, s, x, y, color=WHITE, size="small", bg=None):
        self._color(color, bg)
        self._scale_for(size)
        self.target.drawString(str(s), int(x), int(y), self._font(size)[1])

    def text_centered(self, s, cx, y, color=WHITE, size="small", bg=None):
        self._color(color, bg)
        self._scale_for(size)
        f = self._font(size)[1]
        try:
            self.target.drawCenterString(str(s), int(cx), int(y), f)
        except Exception:
            self.target.drawString(str(s), int(cx - self.text_width(s, size) // 2), int(y), f)

    def text_right(self, s, xr, y, color=WHITE, size="small", bg=None):
        self._color(color, bg)
        self._scale_for(size)
        f = self._font(size)[1]
        try:
            self.target.drawRightString(str(s), int(xr), int(y), f)
        except Exception:
            self.target.drawString(str(s), int(xr - self.text_width(s, size)), int(y), f)

    def text_middle(self, s, cx, cy, color=WHITE, size="small"):
        """Centred at (cx, cy) horizontally AND vertically."""
        px = self._font(size)[0]
        self.text_centered(s, cx, int(cy - px * 0.58), color, size)
