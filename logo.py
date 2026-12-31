"""
Logo above the clock (clock page).

The logo is chosen in the web interface (page System) and converted THERE, in the browser: scaled to the
right size, transparency merged onto the black background, recoloured if wanted (e.g. dark grey text made
light) and uploaded as an uncompressed 24 bit BMP (POST /api/logo).

Why BMP: M5.Lcd (M5GFX) draws BMP directly without a decoder, the format is unambiguous (no questions of
byte order as with raw RGB565) and can be drawn in pure Python if necessary.

Drawing (draw()):
  mode "auto"   -- Lcd.drawBmp(data) or Lcd.drawImage(data), the file is read into memory
                   once and cached; if that fails with an exception -> Python variant
  mode "python" -- evaluates the file itself, draws runs of pixels of the same colour per
                   line with fillRect (black runs are left out, the background is already
                   black). The runs are calculated once and cached -> fast afterwards.
"""

import io
import os
import struct

PATH = "/flash/logo.bmp"     # on the device; on the PC use_data_dir() sets the path
# Logo that comes with the program, packed (LGP1). It is shown as long as there is no logo of the user's own.
# It stays in memory after unpacking: as a BMP it would take 264 KB of the flash, which has little room.
DEFAULT = "/flash/web/default-logo.lgp"
_default = None              # unpacked: BMP (bytearray), b"" = missing or damaged


def use_data_dir():
    """Take the path from config_store (PC/tests)."""
    global PATH, DEFAULT
    import config_store
    PATH = config_store.path("logo.bmp")
    DEFAULT = __file__.replace("\\", "/").rsplit("/", 1)[0] + "/web/default-logo.lgp"


def path():
    return PATH
# Tab5 (1280x720): logo above the clock, in the area ZONE_Y0..TOP_AREA (below the status bar)
MAX_W = 800
MAX_H = 180
ZONE_Y0 = 64           # = screens.TOP (height of the status bar)
TOP_AREA = 276         # the time starts below (screens.CLOCK)
HEADER = 54            # BITMAPFILEHEADER (14) + BITMAPINFOHEADER (40)


def _row_bytes(w):
    return (w * 3 + 3) & ~3


MAX_BYTES = HEADER + _row_bytes(MAX_W) * MAX_H + 1024  # some room for extra headers
# Over HTTPS the Tab5 accepts at most this much: receiving more over TLS stopped the firmware
# (after 64-112 KB no network/USB any more, watchdog). So the browser sends the logo packed
# (LGP1: palette + run lengths, typically a few KB); the Tab5 writes the BMP from it.
UPLOAD_MAX_TLS = 32768
PACK_MAGIC = b"LGP1"


def unpack(data):
    """LGP1 -> finished 24 bit BMP in one go, see unpack_steps."""
    out = None
    for out in unpack_steps(data):
        pass
    return out


def unpack_steps(data):
    """Generator: LGP1 -> finished 24 bit BMP (bytearray, from bottom to top) as the last value, None before
    (hands over every few lines). Raises ValueError.
    Structure: b"LGP1", width u16, height u16, colours u16 (1-256), palette (R, G, B each),
    then per line (from the top) runs (count 1-255, colour index) until the line is full."""
    if len(data) < 10 or data[:4] != PACK_MAGIC:
        raise ValueError("not a packed logo")
    w, h, n = struct.unpack_from("<HHH", data, 4)
    if not (0 < w <= MAX_W and 0 < h <= MAX_H):
        raise ValueError("logo must be at most {}x{} px (got {}x{})".format(MAX_W, MAX_H, w, h))
    if not 1 <= n <= 256 or len(data) < 10 + 3 * n:
        raise ValueError("bad palette")
    pal = []
    for i in range(n):
        o = 10 + 3 * i
        pal.append(bytes((data[o + 2], data[o + 1], data[o])))     # BMP: B, G, R
    rb = _row_bytes(w)
    out = bytearray(HEADER + rb * h)
    struct.pack_into("<2sIHHI", out, 0, b"BM", len(out), 0, 0, HEADER)
    struct.pack_into("<IiiHHIIiiII", out, 14, 40, w, h, 1, 24, 0, rb * h, 2835, 2835, 0, 0)
    # For every slice that is written MicroPython moves everything behind it as well (also with a memoryview). In the
    # whole picture that took 10 s on the Tab5, so write into a view of one line only.
    mv = memoryview(out)
    p = 10 + 3 * n
    end = len(data)
    for y in range(h):
        o = HEADER + (h - 1 - y) * rb          # BMP from the bottom
        line = mv[o:o + rb]
        x = 0
        while x < w:
            if p + 1 >= end:
                raise ValueError("packed logo incomplete")
            cnt, idx = data[p], data[p + 1]
            p += 2
            if cnt == 0 or x + cnt > w or idx >= n:
                raise ValueError("packed logo damaged")
            line[3 * x:3 * (x + cnt)] = pal[idx] * cnt
            x += cnt
        if y & 7 == 7:
            yield None
    if p != end:
        raise ValueError("packed logo has extra data")
    yield out


def default_steps():
    """Generator: load the logo that comes with the program into memory (once)."""
    global _default
    if _default is not None:
        return
    out = b""
    try:
        with open(DEFAULT, "rb") as f:
            data = f.read()
        for out in unpack_steps(data):
            yield
    except (OSError, ValueError) as e:
        print("Logo: default not usable:", e)
        out = b""
    _default = out


def default_bytes():
    for _ in default_steps():
        pass
    return _default


# Counted up at every upload/deletion/saving of settings ->
# main.display_task then draws the clock page again, caches expire.
VERSION = 0
_cache_key = None
_cache_bytes = None
_cache_runs = None


def changed():
    global VERSION, _cache_key, _cache_bytes, _cache_runs, _cache_blend
    VERSION += 1
    _cache_key = _cache_bytes = _cache_runs = _cache_blend = None


def parse_header(hdr):
    """-> dict(w, h, offset, bottom_up, row_bytes). Raises ValueError."""
    if len(hdr) < HEADER or hdr[0:2] != b"BM":
        raise ValueError("not a BMP file")
    offset = struct.unpack_from("<I", hdr, 10)[0]
    w, h = struct.unpack_from("<ii", hdr, 18)
    bpp, comp = struct.unpack_from("<HI", hdr, 28)
    if bpp != 24 or comp != 0:
        raise ValueError("BMP must be 24-bit uncompressed")
    bottom_up = h > 0
    h = abs(h)
    if not (0 < w <= MAX_W and 0 < h <= MAX_H):
        raise ValueError("logo must be at most {}x{} px (got {}x{})".format(MAX_W, MAX_H, w, h))
    if offset < HEADER:
        raise ValueError("bad pixel offset")
    return {"w": w, "h": h, "offset": offset, "bottom_up": bottom_up, "row_bytes": _row_bytes(w)}


_info_cache = [None, None]      # [VERSION, info]


def info_cached():
    """info() for the clock: read the file only once,
    again only after changed() (new logo)."""
    if _info_cache[0] != VERSION:
        _info_cache[1] = info()
        _info_cache[0] = VERSION
    return _info_cache[1]


def info(path=None):
    """Check the logo file -> dict (with "bytes") or None if it is missing or invalid. Without path: the logo to
    show, i.e. the user's own or else the one that comes with the program ("default": True)."""
    if path is None:
        inf = info(PATH)
        if inf is None and default_bytes():
            inf = parse_header(_default)
            inf["bytes"] = len(_default)
            inf["default"] = True
        return inf
    try:
        size = os.stat(path)[6]
        with open(path, "rb") as f:
            inf = parse_header(f.read(HEADER))
    except (OSError, ValueError):
        return None
    if size < inf["offset"] + inf["row_bytes"] * inf["h"]:
        return None
    inf["bytes"] = size
    return inf


def position(inf, screen_w):
    """At the top in the middle, vertically centred in the area ZONE_Y0..TOP_AREA."""
    return (screen_w - inf["w"]) // 2, ZONE_Y0 + max(2, (TOP_AREA - ZONE_Y0 - inf["h"]) // 2)


def _load_bytes():
    global _cache_key, _cache_bytes
    if _cache_key != ("b", VERSION) or _cache_bytes is None:
        if info_cached().get("default"):
            _cache_bytes = _default
        else:
            with open(PATH, "rb") as f:
                _cache_bytes = f.read()
        _cache_key = ("b", VERSION)
    return _cache_bytes


def _runs(inf):
    """Runs of the same colour per line: [(dx, dy, len, 0xRRGGBB), ...]."""
    global _cache_runs
    if _cache_runs is not None and _cache_runs[0] == VERSION:
        return _cache_runs[1]
    w, h, rb = inf["w"], inf["h"], inf["row_bytes"]
    out = []
    with (io.BytesIO(_default) if inf.get("default") else open(PATH, "rb")) as f:
        f.seek(inf["offset"])
        for r in range(h):
            row = f.read(rb)
            dy = (h - 1 - r) if inf["bottom_up"] else r
            start = 0
            prev = None
            for px in range(w + 1):
                if px < w:
                    i = px * 3
                    c = (row[i + 2] << 16) | (row[i + 1] << 8) | row[i]   # BMP: B, G, R
                else:
                    c = -1                                                  # end of line
                if c != prev:
                    if prev is not None and prev != 0:                      # black = background
                        out.append((start, dy, px - start, prev))
                    start = px
                    prev = c
    _cache_runs = (VERSION, out)
    return out


def on_background(c, bg):
    """Put a logo colour (calculated on black) onto another background:
    dark parts become transparent, light ones stay (colour scheme, display.py)."""
    if not bg:
        return c
    r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
    a = max(r, g, b) / 255.0
    out = 0
    for sh, v in ((16, r), (8, g), (0, b)):
        out |= min(255, int(v + ((bg >> sh) & 255) * (1.0 - a) + 0.5)) << sh
    return out


_cache_blend = None    # (VERSION, bg, bytearray): logo already calculated onto a coloured background
_buf = None            # buffer for it, is reused (allocating large blocks is expensive on the Tab5)


def prepare_at_boot(bg):
    """At the start (before the loop): convert the logo for the colour scheme, so that the clock page
    only draws it. Takes ~1.7 s once, but still while starting."""
    try:
        inf = info_cached()
        if inf:
            for _ in blend_steps(inf, bg):
                pass
    except Exception as e:
        print("Logo: prepare failed:", e)


def blended_ready(bg):
    """True if the logo has already been converted for this background colour (or bg is black)."""
    return not bg or (_cache_blend is not None and _cache_blend[0] == VERSION and _cache_blend[1] == bg)


def blend_steps(inf, bg):
    """Generator: calculates the logo line by line onto the background and hands over after every line
    (Tab5: ~12 ms per line of 627 px; in one go it was 1.7 s for the whole logo). Cached afterwards."""
    if blended_ready(bg):
        return
    for _ in _blend(inf, bg):
        yield


def _blended_bytes(inf, bg):
    """Logo file with the background calculated in (colour scheme) -- once per logo and colour,
    then the firmware draws it like the original with ONE call of drawBmp.
    The pages calculate with blend_steps() in small steps before; here only the rest in one go."""
    if not blended_ready(bg):
        for _ in _blend(inf, bg):
            pass
    return _cache_blend[2]


def _blend(inf, bg):
    """Read the file in 16 KB pieces directly into the result buffer and convert it there -- without copies
    (Tab5: reading + bytearray(src) + bytes(out) took ~220 ms together in two steps)."""
    global _cache_blend, _buf
    _cache_blend = None
    size = inf["bytes"]
    out = _buf
    if out is None or len(out) != size:
        # New block of 263 KB: searching the 20 MB heap takes 50-110 ms on the Tab5 -> allocate it at the start
        # (prepare_at_boot) and reuse it afterwards (new logo of the same size, other colour scheme)
        _buf = None
        out = _buf = bytearray(size)
    if inf.get("default"):
        out[:] = _default
    elif _cache_key == ("b", VERSION) and _cache_bytes is not None and len(_cache_bytes) == size:
        out[:] = _cache_bytes
    else:
        mv = memoryview(out)
        pos = 0
        with open(PATH, "rb") as f:
            while pos < len(out):
                n = f.readinto(mv[pos:pos + 16384])
                if not n:
                    break
                pos += n
                yield
        del mv
    # per channel: new = old + background * (1 - brightness/255), as a table over the brightness (0..255)
    tb = bytes(((bg & 255) * (255 - m) + 127) // 255 for m in range(256))
    tg = bytes((((bg >> 8) & 255) * (255 - m) + 127) // 255 for m in range(256))
    tr = bytes((((bg >> 16) & 255) * (255 - m) + 127) // 255 for m in range(256))
    w, h, rb, off = inf["w"], inf["h"], inf["row_bytes"], inf["offset"]
    for r in range(h):
        i = off + r * rb
        end = i + 3 * w
        while i < end:
            b, g, rr = out[i], out[i + 1], out[i + 2]
            m = b if b > g else g
            if rr > m:
                m = rr
            if m < 255:
                v = b + tb[m]
                out[i] = v if v < 256 else 255
                v = g + tg[m]
                out[i + 1] = v if v < 256 else 255
                v = rr + tr[m]
                out[i + 2] = v if v < 256 else 255
            i += 3
        yield
    _cache_blend = (VERSION, bg, out)


def _draw_python(lcd, x, y, inf, bg=0, scale=1.0):
    blend = {}
    for dx, dy, n, c in _runs(inf):
        if bg:
            if c not in blend:
                blend[c] = on_background(c, bg)
            c = blend[c]
        if scale != 1.0:
            lcd.fillRect(x + int(dx * scale), y + int(dy * scale), max(1, int(n * scale + 0.5)),
                         max(1, int(scale + 0.5)), c)
        else:
            lcd.fillRect(x + dx, y + dy, n, 1, c)
    return True


def draw(lcd, x, y, mode="auto", inf=None, bg=0, scale=1.0):
    """Draws the logo with its upper left corner at (x, y). -> True/False.
    bg: background colour of the scheme; not black -> the logo is converted to this
    colour once and cached (otherwise the firmware would show the black background
    of the BMP as a box).
    scale < 1: draw it smaller -- done by the firmware (M5GFX drawBmp scaleX/scaleY), costs nothing extra."""
    inf = inf or info()
    if not inf:
        return False
    if mode != "python":
        try:
            data = _blended_bytes(inf, bg) if bg else _load_bytes()
            for name in ("drawBmp", "drawImage"):
                fn = getattr(lcd, name, None)
                if fn is None:
                    continue
                try:
                    if scale != 1.0:
                        fn(data, x, y, 0, 0, 0, 0, scale, scale)
                    else:
                        fn(data, x, y)
                    return True
                except Exception as e:
                    print("Logo: {} failed ({}), trying next".format(name, e))
        except Exception as e:
            print("Logo: load failed:", e)
    try:
        return _draw_python(lcd, x, y, inf, bg, scale)
    except Exception as e:
        print("Logo: python draw failed:", e)
        return False
