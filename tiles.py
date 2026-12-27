"""
Map: positions in web mercator and the map pictures ("tiles", PNG, 256 x 256) from the server.

Map: TopPlusOpen of the German Federal Agency for Cartography and Geodesy (BKG), free for every use, world-wide. The source has to be
shown (SOURCE). The server sees which part of the map is looked at, so tiles are only loaded while the page Map asks for them (want()).

The tiles come one after the other over ONE connection, in small pieces with pauses (large amounts over TLS without pauses have
stopped the Tab5), and are kept in memory only. The certificate is not checked: public pictures, nothing of ours is sent.

Positions are whole numbers of 28 bits (0 = west/north edge of the world): the floats of the device have only 24 bits.
"""

import math
import select
import socket

import app_info
import hal
import httpc
import ntp_clock

SOURCE = "(c) BKG ({}) dl-de/by-2-0"       # with the year in which the tiles were loaded
SERVER = [True, "sgx.geodatenzentrum.de", 443, "/wmts_topplus_open/tile/1.0.0/web/default/WEBMERCATOR/{z}/{y}/{x}.png"]
SIZE, BITS = 256, 28
MIN_ZOOM, MAX_ZOOM = 3, 16
KEEP_BYTES = 4 * 1024 * 1024
MAX_TILE = 200000
IDLE_MS = 4000                  # then the connection is closed
RETRY_MS = 8000
CACHE = {}                      # (z, x, y) -> PNG, b"" = there is no such tile
_USED = []                      # keys of CACHE, the latest at the end
_WANT = []
STATE = {"bytes": 0, "error": ""}
ON_TILE = []                    # functions to call when a tile has arrived


# ---------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------
def project(lat, lon):
    """Millionths of a degree -> (x, y)"""
    x = ((lon + 180000000) << BITS) // 360000000
    a = math.radians(min(abs(lat), 85000000) / 1000000)
    t = math.tan(a)
    d = math.log(t + math.sqrt(t * t + 1)) / math.pi / 2
    half = 1 << BITS - 1
    d = int(d * (1 << BITS))
    return min(max(x, 0), (1 << BITS) - 1), half - d if lat >= 0 else half + d


def fit(points, w, h):
    """-> (zoom, x, y) that shows all points in w x h pixels"""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    z = 13
    while z > MIN_ZOOM and ((x1 - x0) >> BITS - 8 - z > w or (y1 - y0) >> BITS - 8 - z > h):
        z -= 1
    return z, (x0 + x1) // 2, (y0 + y1) // 2


def km(a, b):
    """Distance of two (lat, lon) in millionths of a degree"""
    la, lb = math.radians(a[0] / 1000000), math.radians(b[0] / 1000000)
    dy = math.sin(math.radians((b[0] - a[0]) / 1000000) / 2)
    dx = math.sin(math.radians((b[1] - a[1]) / 1000000) / 2)
    return 12742 * math.asin(min(1, math.sqrt(dy * dy + math.cos(la) * math.cos(lb) * dx * dx)))


# ---------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------
def get(key):
    """PNG, b"" = there is none, None = not loaded yet"""
    t = CACHE.get(key)
    if t is not None and _USED[-1] != key:
        _USED.remove(key)
        _USED.append(key)
    return t


def want(keys):
    """These tiles are on the screen now, the most important first; [] = stop loading."""
    _WANT[:] = [k for k in keys if k not in CACHE]


def _store(key, png):
    if key not in CACHE:
        CACHE[key] = png
        _USED.append(key)
        STATE["bytes"] += len(png)
        while STATE["bytes"] > KEEP_BYTES:
            STATE["bytes"] -= len(CACHE.pop(_USED.pop(0)))


class _Conn:
    def __init__(self, sock, stream):
        self.sock, self.c, self.buf = sock, stream, b""

    def close(self):
        for x in ((self.c, self.sock) if self.c is not self.sock else (self.sock,)):
            try:
                x.close()
            except Exception:
                pass

    async def _io(self, f, arg, deadline):
        while True:
            try:
                return f(arg)
            except OSError as e:
                if e.args[0] not in httpc._EAGAIN:
                    raise
            await httpc._tls_pause(deadline)

    async def _more(self, deadline):
        part = await self._io(self.c.recv, 1024, deadline)
        if not part:
            raise OSError("connection closed")
        await hal.sleep_ms(2)                       # display, node and WiFi in between
        return part

    async def _line(self, deadline):
        while b"\r\n" not in self.buf:
            if len(self.buf) > 8192:
                raise ValueError("no HTTP answer")
            self.buf += await self._more(deadline)
        i = self.buf.find(b"\r\n")
        line, self.buf = self.buf[:i], self.buf[i + 2:]
        return line

    async def _take(self, n, out, deadline):
        if len(out) + n > MAX_TILE:
            raise ValueError("tile too large")
        while n:
            if not self.buf:
                self.buf = await self._more(deadline)
            part, self.buf = self.buf[:n], self.buf[n:]
            out.extend(part)
            n -= len(part)

    async def fetch(self, path):
        """-> (status, content, may the connection be used again)"""
        deadline = hal.ticks_add(hal.ticks_ms(), 12000)
        req = "GET {} HTTP/1.1\r\nHost: {}\r\nUser-Agent: tab5-meshcore/{} (+https://github.com/oxinon/tab5-meshcore)\r\nAccept: image/png\r\n\r\n".format(
            path, SERVER[1], app_info.VERSION).encode()
        while req:
            req = req[await self._io(self.c.send, req, deadline) or 0:]
        status = int((await self._line(deadline)).split()[1])
        size, chunked, keep = None, False, True
        while True:
            line = (await self._line(deadline)).lower()
            if not line:
                break
            if line.startswith(b"content-length:"):
                size = int(line[15:])
            elif line.startswith(b"transfer-encoding:"):
                chunked = b"chunked" in line
            elif line.startswith(b"connection:") and b"close" in line:
                keep = False
        out = bytearray()
        if chunked:
            while True:
                n = int((await self._line(deadline)).split(b";")[0], 16)
                await self._take(n, out, deadline)
                await self._line(deadline)
                if not n:
                    break
        elif size is not None:
            await self._take(size, out, deadline)
        else:
            raise ValueError("no length in the answer")
        return status, bytes(out), keep


async def _connect():
    tls, host, port = SERVER[:3]
    deadline = hal.ticks_add(hal.ticks_ms(), 8000)
    ip = await ntp_clock.lookup(host, None, 3000)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setblocking(False)
        try:
            s.connect(socket.getaddrinfo(ip, port)[0][-1])
        except OSError as e:
            if e.args[0] not in httpc._EINPROGRESS:
                raise
        poller = select.poll()
        poller.register(s, select.POLLOUT)
        if await httpc._wait_ready(poller, select.POLLOUT, deadline) & (httpc._POLLERR | httpc._POLLHUP):
            raise OSError("connection refused")
        return _Conn(s, httpc._Tls(s, host) if tls else s)
    except BaseException:
        s.close()
        raise


async def _load():
    """Loads what is wanted until nothing has been wanted for IDLE_MS."""
    conn = None
    idle = hal.ticks_ms()
    try:
        while True:
            if not _WANT:
                if hal.ticks_diff(hal.ticks_ms(), idle) > IDLE_MS:
                    return
                await hal.sleep_ms(50)
                continue
            key = _WANT[0]
            conn = conn or await _connect()
            status, png, keep = await conn.fetch(SERVER[3].format(z=key[0], x=key[1], y=key[2]))
            if status == 200 and png[:4] == b"\x89PNG":
                _store(key, png)
            elif status in (400, 404):
                _store(key, b"")
            else:
                raise OSError("HTTP {}".format(status))
            if key in _WANT:
                _WANT.remove(key)
            httpc.LAST_OK[0] = idle = hal.ticks_ms()
            STATE["error"] = ""
            for f in ON_TILE:
                f()
            if not keep:
                conn.close()
                conn = None
            await hal.sleep_ms(30)
    finally:
        if conn:
            conn.close()


async def task():
    while True:
        await hal.sleep_ms(100)
        if not _WANT:
            continue
        try:
            async with httpc._TLS_LOCK:
                await _load()
        except (OSError, ValueError, IndexError) as e:
            print("tiles:", repr(e))
            ntp_clock.forget(SERVER[1])
            STATE["error"] = httpc.describe(e)
            for f in ON_TILE:
                f()
            await hal.sleep_ms(RETRY_MS)
