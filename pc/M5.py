"""Replacement for the M5 module of the UIFlow2 firmware (only PC: simulator/tests).

Lcd draws into a simple list of pixels (24 bit ints), so that tests can check that
something was drawn -- and pc/run_pc.py can save the picture as PPM.

M5_PIL=1 (environment): draw text with Montserrat in the sizes of the device (Pillow) and decode BMPs (logo) --
for screenshots. Without it there are only bars and approximate widths (tests)."""
import os as _os

_PIL = None
_REAL = {72: 48, 56: 44}         # "DejaVu72" of the UIFlow2 firmware is in fact Montserrat 48 and so on
if getattr(_os, "environ", {}).get("M5_PIL"):
    try:
        from PIL import Image as _Img, ImageDraw as _Draw, ImageFont as _IFont
        _TTF = "/usr/share/fonts/truetype/montserrat/Montserrat-Medium.ttf"      # package fonts-montserrat
        if not _os.path.exists(_TTF):
            _TTF, _REAL = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", {}
        _IFont.truetype(_TTF, 12)
        _PIL = True
    except Exception:          # pragma: no cover
        _PIL = None
_FCACHE = {}


def _metrics(px):
    """Font "px" of the firmware -> (real size, line height, baseline) like the LVGL fonts
    Montserrat (24: 27/22, 40: 44/36, 44: 49/40, 48: 52/43); 144 = 72 with setTextSize(2)."""
    n = 2 if px >= 144 else 1
    real = _REAL.get(px // n, px // n)
    line, base = {24: (27, 22), 40: (44, 36), 44: (49, 40), 48: (52, 43)}.get(real, (int(real * 1.1), int(real * 0.9)))
    return real * n, line * n, base * n


def _pil_font(px):
    f = _FCACHE.get(px)
    if f is None:
        f = _FCACHE[px] = _IFont.truetype(_TTF, max(6, _metrics(px)[0]))
    return f


class _Font:
    def __init__(self, px):
        self.px = px


class _Fonts:
    DejaVu9 = _Font(9)
    DejaVu12 = _Font(12)
    DejaVu18 = _Font(18)
    DejaVu24 = _Font(24)
    DejaVu40 = _Font(40)
    DejaVu56 = _Font(56)
    DejaVu72 = _Font(72)


class _Surface:
    FONTS = _Fonts

    def __init__(self, w=1280, h=720):
        self.w, self.h = w, h
        self.calls = 0
        self.texts = []
        self.fg = 0xFFFFFF
        self.font = None
        self.pix = bytearray(w * h * 3)

    def width(self):
        return self.w

    def height(self):
        return self.h

    def setRotation(self, r):
        w, h = (1280, 720) if r % 2 else (720, 1280)
        if (w, h) != (self.w, self.h):
            self.w, self.h = w, h
            self.pix = bytearray(w * h * 3)

    def setTextSize(self, n):
        self.text_size = n

    def _fill(self, x, y, w, h, c):
        self.calls += 1
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(self.w, int(x + w)), min(self.h, int(y + h))
        if x1 <= x0 or y1 <= y0:
            return
        r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
        row = bytes((r, g, b)) * (x1 - x0)
        for yy in range(y0, y1):
            i = (yy * self.w + x0) * 3
            self.pix[i:i + len(row)] = row

    def fillScreen(self, c):
        self.texts = []
        self._fill(0, 0, self.w, self.h, c)

    def fillRect(self, x, y, w, h, c):
        self._fill(x, y, w, h, c)

    def drawRect(self, x, y, w, h, c):
        self._fill(x, y, w, 1, c)
        self._fill(x, y + h - 1, w, 1, c)
        self._fill(x, y, 1, h, c)
        self._fill(x + w - 1, y, 1, h, c)

    def drawLine(self, x0, y0, x1, y1, c):
        n = max(abs(x1 - x0), abs(y1 - y0), 1)
        for i in range(n + 1):
            self._fill(x0 + (x1 - x0) * i // n, y0 + (y1 - y0) * i // n, 1, 1, c)

    def fillCircle(self, x, y, r, c):
        for dy in range(-r, r + 1):
            dx = int((r * r - dy * dy) ** 0.5)
            self._fill(x - dx, y + dy, 2 * dx + 1, 1, c)

    def fillArc(self, x, y, r0, r1, a0, a1, c):
        import math
        a = a0
        while a <= a1:
            ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
            for r in range(int(r0), int(r1) + 1):
                self._fill(x + r * ca, y + r * sa, 1, 1, c)
            a += 2

    def drawRoundRect(self, x, y, w, h, r, c):
        """Like M5GFX: straight sides and quarter circles"""
        self._fill(x + r, y, w - 2 * r, 1, c)
        self._fill(x + r, y + h - 1, w - 2 * r, 1, c)
        self._fill(x, y + r, 1, h - 2 * r, c)
        self._fill(x + w - 1, y + r, 1, h - 2 * r, c)
        for dy in range(r + 1):
            a, b = int((r * r - dy * dy) ** 0.5), int((r * r - (dy + 1) ** 2) ** 0.5) if dy < r else 0
            for yy in (y + r - dy, y + h - 1 - r + dy):
                self._fill(x + r - a, yy, max(1, a - b), 1, c)
                self._fill(x + w - 1 - r + min(a, b + 1), yy, max(1, a - b), 1, c)

    def fillRoundRect(self, x, y, w, h, r, c):
        self._fill(x + r, y, w - 2 * r, h, c)
        self._fill(x, y + r, w, h - 2 * r, c)
        for cx, cy in ((x + r, y + r), (x + w - r - 1, y + r), (x + r, y + h - r - 1), (x + w - r - 1, y + h - r - 1)):
            self.fillCircle(cx, cy, r, c)

    def drawPixel(self, x, y, c):
        self._fill(x, y, 1, 1, c)

    def drawJpg(self, data, x=0, y=0, *ignored):
        """Draw a JPG (bytes) -- with PIL on the PC, otherwise only counted."""
        self.calls += 1
        if not _PIL:
            return
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(bytes(data))).convert("RGB")
        w, h = im.size
        raw = im.tobytes()
        for yy in range(h):
            ty = y + yy
            if 0 <= ty < self.h:
                n = max(0, min(w, self.w - x))
                i = (ty * self.w + x) * 3
                self.pix[i:i + n * 3] = raw[yy * w * 3:yy * w * 3 + n * 3]

    def drawPng(self, data, x=0, y=0, maxW=0, maxH=0, offX=0, offY=0, *ignored):
        """Part of a PNG: from (offX, offY), at most maxW x maxH."""
        self.calls += 1
        self.pngs = getattr(self, "pngs", 0) + 1
        assert x >= 0 and y >= 0 and maxW > 0 and maxH > 0 and offX >= 0 and offY >= 0
        if not _PIL:
            self._fill(x, y, maxW, maxH, 0xCCDDCC)
            return
        import io
        im = _Img.open(io.BytesIO(bytes(data))).convert("RGB").crop((offX, offY, offX + maxW, offY + maxH))
        w, h = im.size
        raw = im.tobytes()
        for yy in range(h):
            i = ((y + yy) * self.w + x) * 3
            self.pix[i:i + w * 3] = raw[yy * w * 3:(yy + 1) * w * 3]

    def fillTriangle(self, x0, y0, x1, y1, x2, y2, c):
        """Filled triangle (lines like M5GFX: both edges, span per line)."""
        p = sorted(((int(x0), int(y0)), (int(x1), int(y1)), (int(x2), int(y2))), key=lambda q: q[1])
        (ax, ay), (bx, by), (cx, cy) = p
        if cy == ay:
            lo, hi = min(ax, bx, cx), max(ax, bx, cx)
            self._fill(lo, ay, hi - lo + 1, 1, c)
            return
        for y in range(ay, cy + 1):
            xa = ax + (cx - ax) * (y - ay) / (cy - ay)
            if y < by or by == cy:
                xb = ax + (bx - ax) * (y - ay) / (by - ay) if by != ay else bx
            else:
                xb = bx + (cx - bx) * (y - by) / (cy - by)
            lo, hi = int(round(min(xa, xb))), int(round(max(xa, xb)))
            self._fill(lo, y, hi - lo + 1, 1, c)

    def setTextColor(self, fg, bg=0):
        # like UIFlow2: without a second value the background is 0 (black) and is painted behind the
        # text; it is transparent only if foreground = background colour
        self.fg = fg
        self.bg = bg

    def setFont(self, font):
        self.font = font

    # proportional font like DejaVu on the Tab5: "1" and ":" are narrower
    _ADV = {"1": 0.4, ":": 0.3, " ": 0.3, ".": 0.3}

    @staticmethod
    def _w(s, font):
        px = font.px if font else 12
        if _PIL:
            return int(_pil_font(px).getlength(str(s)) + 0.5)
        px = _metrics(px)[0]               # real size of the font on the device
        return int(sum(_Surface._ADV.get(c, 0.6) for c in str(s)) * px + 0.5)

    def textWidth(self, s, *ignored):
        # like UIFlow2: measured with the font set by setFont(),
        # a second parameter is NOT used; setTextSize magnifies too
        return self._w(s, self.font) * getattr(self, "text_size", 1)

    def _text(self, s, x, y, font):
        n = getattr(self, "text_size", 1)
        if n != 1:                         # setTextSize: like a font n times as large
            font = _Font((font.px if font else 12) * n)
        px = font.px if font else 12
        self.texts.append(str(s))
        self.text_pos = getattr(self, "text_pos", [])
        self.text_pos.append((str(s), int(x), self._w(s, font)))
        if getattr(self, "bg", self.fg) != self.fg:
            self._fill(x, y, self._w(s, font), _metrics(px)[1], self.bg)
        if not _PIL:
            # indicate text as a bar (real height of the font, width as drawn)
            px = _metrics(px)[0]
            self._fill(x, y + px // 4, self._w(s, font), max(1, px // 2), self.fg)
            return
        w, h = self._w(s, font) + 2, _metrics(px)[1]
        m = _Img.new("L", (w, h), 0)
        _Draw.Draw(m).text((0, _metrics(px)[2]), str(s), font=_pil_font(px), fill=255, anchor="ls")
        md = m.load()
        fr, fg_, fb = (self.fg >> 16) & 255, (self.fg >> 8) & 255, self.fg & 255
        x, y = int(x), int(y)
        for yy in range(h):
            Y = y + yy
            if not 0 <= Y < self.h:
                continue
            for xx in range(w):
                a = md[xx, yy]
                X = x + xx
                if a and 0 <= X < self.w:
                    i = (Y * self.w + X) * 3
                    p = self.pix
                    p[i] = (fr * a + p[i] * (255 - a)) // 255
                    p[i + 1] = (fg_ * a + p[i + 1] * (255 - a)) // 255
                    p[i + 2] = (fb * a + p[i + 2] * (255 - a)) // 255

    def drawString(self, s, x, y, font=None):
        self._text(s, x, y, font)

    def drawCenterString(self, s, x, y, font=None):
        self._text(s, x - self._w(s, font) * getattr(self, "text_size", 1) // 2, y, font)

    def drawRightString(self, s, x, y, font=None):
        self._text(s, x - self._w(s, font) * getattr(self, "text_size", 1), y, font)

    def drawBmp(self, data, x=0, y=0, maxW=0, maxH=0, offX=0, offY=0, scaleX=1.0, scaleY=0.0):
        """Like M5GFX: scaleY 0 = as scaleX (nearest neighbour)."""
        self.bmp_calls = getattr(self, "bmp_calls", []) + [(int(x), int(y), scaleX, scaleY)]
        if not _PIL:
            self._fill(x, y, 40, 20, 0xC9A15A)
            return
        import io
        im = _Img.open(io.BytesIO(bytes(data))).convert("RGB")
        sx = float(scaleX) if scaleX not in (True, None) else 1.0
        sy = float(scaleY) if scaleY else sx
        w, h = max(1, int(im.size[0] * sx)), max(1, int(im.size[1] * sy))
        im = im.resize((w, h), _Img.NEAREST)
        px = im.load()
        for yy in range(h):
            for xx in range(w):
                r, g, b = px[xx, yy]
                self._fill(int(x) + xx, int(y) + yy, 1, 1, (r << 16) | (g << 8) | b)

    def show(self):
        pass


class _Canvas(_Surface):
    def __init__(self, lcd, w, h):
        _Surface.__init__(self, w, h)
        self.lcd = lcd

    def push(self, x, y):
        self.lcd.pushes += 1
        if (self.w, self.h) == (self.lcd.w, self.lcd.h) and (x, y) == (0, 0):
            self.lcd.pix[:] = self.pix
            self.lcd.texts = list(self.texts)
            return
        for yy in range(self.h):                      # partial canvas at (x, y)
            ty = y + yy
            if 0 <= ty < self.lcd.h:
                n = max(0, min(self.w, self.lcd.w - x))
                i, j = (ty * self.lcd.w + x) * 3, yy * self.w * 3
                self.lcd.pix[i:i + n * 3] = self.pix[j:j + n * 3]

    def delete(self):
        pass


class _Lcd(_Surface):
    def __init__(self):
        _Surface.__init__(self)
        self.pushes = self.shown = 0
        self.brightness = 127

    def newCanvas(self, w, h, bpp=16, psram=True):
        return _Canvas(self, w, h)

    def show(self, _img, _x, _y, _w, _h):      # picture of the camera
        self.shown += 1

    def getBrightness(self):
        return self.brightness

    def setBrightness(self, brightness):
        self.brightness = brightness

    def save_ppm(self, path):
        with open(path, "wb") as f:
            f.write("P6\n{} {}\n255\n".format(self.w, self.h).encode())
            f.write(bytes(self.pix))


Lcd = _Lcd()
Display = Lcd


class _Btn:
    def __init__(self):
        self.pressed = False

    def wasPressed(self):
        p, self.pressed = self.pressed, False
        return p


BtnA, BtnB, BtnC = _Btn(), _Btn(), _Btn()


class _Touch:
    def getCount(self):
        return 0

    def getX(self):
        return 0

    def getY(self):
        return 0


Touch = _Touch()


class _Imu:
    accel = (0.001, -0.002, 1.0)        # flat on the table

    def getAccel(self):
        return self.accel


Imu = _Imu()


class _Power:
    def getBatteryLevel(self):
        return 100

    def getBatteryVoltage(self):
        return 4150

    def isCharging(self):
        return True

    def setVibration(self, v):
        pass


Power = _Power()


def begin():
    pass


def update():
    pass
