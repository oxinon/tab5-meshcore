"""HTTP/HTTPS server (asyncio) -- system part.

HTTPS with a self-signed certificate (port 80 redirects), login (auth.py), keep-alive, pages from
/flash/web with a common head (head.html), static files with a version mark (?v=) and precompressed .gz files.

Pages: come from app.PAGES (application) plus the system page (SYSTEM_PAGE). Navigation, menu,
heading and page number are inserted by _page() into head.html -- a new page is an entry in
app.PAGES and an HTML file in web/.

System API:
  without login (GET, also over http):  /api/data (app.data())  + app.OPEN_GET
  GET  /login, POST /api/login, /logout, GET /api/auth, POST /api/password
  GET  /api/status                        system + "app": app.status()
  GET/POST /api/config                    all settings (secrets masked, see SECRET_KEYS)
  GET  /api/display-themes                presets of the colour scheme of the display
  GET  /api/logo, /logo.bmp; POST /api/logo (BMP from the browser), /api/logo-delete
  POST /api/time                          time of the browser (access point without NTP)
  GET  /api/wifi-scan, POST /api/restart, POST /api/web (colour variant of the web interface)
Application: app.route(...) gets every other request (after the login check).
"""

import gc
import perf
import json
import os

import app
import app_info
import auth
import config_store
import display_lock
import eth
import hal
import ntp_clock
import display as disp_mod
import levels
import live_state
import logo
import screens

try:
    import uasyncio as asyncio
except ImportError:  # CPython (tests)
    import asyncio
# binascii and time at module level: an import in a function costs ~110-130 ms on slower devices
# (built-in modules are not in sys.modules and are searched in the file system every time)
try:
    import binascii
except ImportError:  # pragma: no cover
    binascii = None
import time as _time


def _base_dir():
    f = globals().get("__file__") or ""
    if "/" in f:
        d = f.rsplit("/", 1)[0]
        # Modules from the ROMFS partition (/rom): the web files are in /flash/web nevertheless
        # (otherwise 500 ENOENT on the login page)
        return "/flash" if d == "/rom" or d.startswith("/rom/") else d
    try:
        cwd = os.getcwd()
    except Exception:
        cwd = ""
    return cwd if cwd and cwd != "/" else "/flash"


WEB_DIR = _base_dir() + "/web"

# set by main.py
CFG = None            # laufende Konfiguration (in-place aktualisiert)
save_now = None       # function: save the settings (with the running state of the application)

_MAX_BODY = 16384
_SEND_CHUNK = 2048
SEND_FLUSH = 8192         # _Conn sends from this many bytes on (TLS record max. 16 KB)
READ_CHUNK = 2048         # _BufReader reads this much at once


def _cfg():
    return CFG if CFG is not None else config_store.load_config()


_REASONS = {200: "OK", 301: "Moved Permanently", 302: "Found", 304: "Not Modified", 400: "Bad Request",
            401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 413: "Payload Too Large",
            429: "Too Many Requests", 500: "Internal Server Error", 503: "Service Unavailable"}

HTTPS = {"active": False, "port": 443, "msg": ""}

# readable without login (GET only): read API for monitoring/test tools
OPEN_GET = ("/api/data",) + tuple(getattr(app, "OPEN_GET", ()))
OPERATOR_POST = tuple(getattr(app, "OPERATOR_POST", ()))     # POST addresses for the role operator
ADMIN_GET = ("/api/users",) + tuple(getattr(app, "ADMIN_GET", ()))
PUBLIC_ROUTES = ("/login", "/api/login", "/logout", "/ui.js")

KEEPALIVE_MAX = 100
# Idle time until closing. Long enough for the browser to keep using the same connection when the page
# changes and for the API requests (every 2-5 s): every new TLS handshake costs
# a lot of computing time (~0.4 s on a Core2).
KEEPALIVE_IDLE_S = 20
FIRST_REQUEST_S = 15
# Browsers open up to 6 connections at once; a TLS handshake takes long. With the
# default of 5 the queue overflows and lwIP resets connections (missing CSS).
LISTEN_BACKLOG = 16
TLS_GATE_S = 3          # first request of an HTTPS connection (with handshake) under the lock
_TLS_GATE = asyncio.Lock()

# System page: always the last one in the navigation
SYSTEM_PAGE = {
    "key": "SYSTEM", "path": "/system", "file": "system.html", "title": "System",
    "sub": "Network, access, display and device", "menu_sub": "Network, access, device",
    "icon": '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M10 3.5V7M14 3.5V7M10 17v3.5M14 17v3.5M3.5 10H7M3.5 14H7M17 10h3.5M17 14h3.5"/>',
}


def pages():
    return list(app.PAGES) + [SYSTEM_PAGE]


# ---------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------
async def _write_all(writer, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    mv = memoryview(data)
    for i in range(0, len(mv), _SEND_CHUNK):
        writer.write(bytes(mv[i:i + _SEND_CHUNK]))
        await writer.drain()


async def send(writer, status, content_type, body, extra=""):
    """Answer with head and body (str or bytes). extra: further header lines, each with \\r\\n."""
    if isinstance(body, str):
        body = body.encode("utf-8")
    header = ("HTTP/1.0 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
              "Cache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\n{}"
              "Connection: close\r\n\r\n").format(status, _REASONS.get(status, "OK"), content_type, len(body), extra)
    await _write_all(writer, header)
    await _write_all(writer, body)


async def send_parts(writer, status, content_type, parts):
    """Answer from finished pieces of bytes: nothing is joined in one go."""
    header = ("HTTP/1.0 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
              "Cache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\n"
              "Connection: close\r\n\r\n").format(status, _REASONS.get(status, "OK"), content_type,
                                                    sum(len(x) for x in parts))
    await _write_all(writer, header)
    for x in parts:
        await _write_all(writer, x)


if hasattr(_time, "ticks_ms"):
    _now_ms, _diff = _time.ticks_ms, _time.ticks_diff
else:  # pragma: no cover - CPython
    def _now_ms():
        return int(_time.monotonic() * 1000)

    def _diff(a, b):
        return a - b


async def send_lines(writer, content_type, lines, extra=""):
    """Large text files (lists with ~1000 lines):
    encode lines from a generator into pieces of ~2 KB, release the loop every ~10 ms,
    then send piece by piece -- no block of 80 KB in one go."""
    parts, cur, size = [], [], 0
    t0 = _now_ms()
    for ln in lines:
        cur.append(ln)
        size += len(ln)
        if size >= 2048:
            parts.append(("\r\n".join(cur) + "\r\n").encode("utf-8"))
            cur, size = [], 0
        if _diff(_now_ms(), t0) >= 10:
            await asyncio.sleep(0)
            t0 = _now_ms()
    if cur:
        parts.append(("\r\n".join(cur) + "\r\n").encode("utf-8"))
    header = ("HTTP/1.0 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
              "Cache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\n{}"
              "Connection: close\r\n\r\n").format(content_type, sum(len(b) for b in parts), extra)
    await _write_all(writer, header)
    for b in parts:
        await _write_all(writer, b)


async def json_response(writer, obj, status=200):
    await send(writer, status, "application/json", json.dumps(obj))


# Web files (below WEB_DIR) change only when installing (followed by a restart): read details and small contents
# once and keep them in RAM. On the Tab5 one os.stat on /flash takes ~10 ms; per static file there were
# 3 of them + opening + reading = 45-75 ms until the first byte.
_STAT = {}                 # path -> (size, time) or None (missing)
_BODY = {}                 # path -> content (bytes), only small files
BODY_CACHE_MAX = 32768     # files up to this size in RAM
BODY_CACHE_TOTAL = 512 * 1024
_BODY_N = [0]


def _cacheable(path):
    return path.startswith(WEB_DIR + "/")


def _stat(path):
    if _cacheable(path):
        hit = _STAT.get(path, False)
        if hit is not False:
            if hit is None:
                raise OSError(2)
            return hit
    try:
        st = os.stat(path)
        r = (st[6], int(st[8]))
    except OSError:
        if _cacheable(path):
            _STAT[path] = None
        raise
    if _cacheable(path):
        _STAT[path] = r
    return r


def _file_size(path):
    return _stat(path)[0]


def _file_mtime(path):
    try:
        return _stat(path)[1]
    except Exception:
        return 0


def _cached_body(path):
    """Content of a small web file from RAM (read from /flash the first time) or None."""
    b = _BODY.get(path)
    if b is not None:
        return b
    if not _cacheable(path):
        return None
    try:
        size = _file_size(path)
    except OSError:
        return None
    if size > BODY_CACHE_MAX or _BODY_N[0] + size > BODY_CACHE_TOTAL:
        return None
    with open(path, "rb") as f:
        b = f.read()
    _BODY[path] = b
    _BODY_N[0] += len(b)
    return b


_PAGES = {}
_TAIL = "</div>\n</div>\n</main>\n<script src=\"/static/assets/js/shell.js?v=__V__\"></script>\n</body></html>\n"
_AV = {}


def asset_version():
    """Version mark of all files below web/static (CRC over name, size, time).

    The pages append it as ?v=... to every CSS/JS/PNG address; the browser may cache
    such requests for a year. After changed files were installed (with a restart)
    there is a new mark and the browser fetches everything again."""
    v = _AV.get(WEB_DIR)
    if v is not None:
        return v
    crc32 = getattr(binascii, "crc32", None)
    acc = [0]

    def walk(d):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return
        for n in names:
            p = d + "/" + n
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st[0] & 0x4000:
                walk(p)
                continue
            b = "{}:{}:{};".format(p, st[6], int(st[8])).encode()
            acc[0] = crc32(b, acc[0]) if crc32 else (acc[0] * 31 + sum(b)) & 0xFFFFFFFF
    walk(WEB_DIR + "/static")
    v = _AV[WEB_DIR] = "{:08x}".format(acc[0] & 0xFFFFFFFF)
    return v


def _tail():
    return _TAIL.replace("__V__", asset_version()).encode()


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _nav(active):
    """Page symbols of the header, entries of the burger menu and the bar at the bottom of narrow windows, from pages()."""
    dots, rows, tabs = [], [], []
    for p in pages():
        act = ' active" aria-current="page"' if p["key"] == active else '"'
        svg = '<svg viewBox="0 0 24 24" aria-hidden="true">{}</svg>'.format(p.get("icon", ""))
        sub = '<b class="nsub" data-noi18n>{}</b>'.format(p["nsub"]) if p.get("nsub") else ""
        dots.append('<a href="{}" class="{} title="{}" aria-label="{}">{}{}</a>'.format(
            p["path"], act, _esc(p["title"]), _esc(p["title"]), svg, sub))
        tabs.append('<a href="{}" class="{}>{}<span>{}</span></a>'.format(p["path"], act, svg, _esc(p["title"])))
        rows.append('<a href="{}" class="settings-row{}>\n<span class="settings-row-icon">{}</span>\n'
                    '<span class="settings-row-text"><span>{}</span><span class="settings-row-sub">{}</span></span>\n'
                    '<span class="settings-row-arrow">›</span>\n</a>'.format(
                        p["path"], act, svg, _esc(p["title"]), _esc(p.get("menu_sub", ""))))
    return "\n".join(dots), "\n".join(rows), "\n".join(tabs)


def fill_template(text, extra=None):
    """Placeholders of the application in head.html and login.html."""
    for k, v in (("__APP__", app_info.NAME), ("__APP_TITLE__", app_info.TITLE), ("__TAGLINE__", app_info.TAGLINE),
                 ("__SLUG__", app_info.SLUG), ("__COPYRIGHT__", app_info.COPYRIGHT),
                 ("__V__", asset_version())):
        text = text.replace(k, v)
    for k, v in (extra or {}).items():
        text = text.replace(k, v)
    return text


def _page(p):
    active = p["key"]
    body_path = WEB_DIR + "/" + p["file"]
    size, mtime = _file_size(body_path), _file_mtime(body_path)
    c = _PAGES.get(active)
    if c is None or c[2] != size or c[3] != mtime:
        with open(WEB_DIR + "/head.html", "rb") as f:
            head = f.read().decode("utf-8")
        num = [x["key"] for x in pages()].index(active) + 1
        dots, rows, tabs = _nav(active)
        head = fill_template(head, {
            "__TITLE__": p["title"], "__NAV__": dots, "__MENU_PAGES__": rows, "__TABS__": tabs,
            "__PN__": '<span class="pn" data-noi18n>{} &middot; </span>'.format(num),
            "__HEADING__": p.get("heading", p["title"]), "__SUB__": p.get("sub", ""),
            "__QUICK__": _quick_links()})
        extra = "".join(('<link rel="stylesheet" href="/static/{0}?v={1}">\n' if n.endswith(".css") else
                         '<script src="/static/{0}?v={1}"></script>\n').format(n, asset_version())
                        for n in p.get("assets", ()))
        if extra:                                  # scripts of the application's pages into the head
            head = head.replace("</head>", extra + "</head>", 1)
        head = head.encode("utf-8")
        total = len(head) + size + len(_tail())
        try:
            crc = binascii.crc32(head) & 0xFFFFFFFF
        except Exception:
            crc = len(head)
        tag = '"{:08x}-{}-{}"'.format(crc, size, mtime)
        c = _PAGES[active] = (head, body_path, size, mtime, total, tag)
    return c


def _quick_links():
    """Quick access in the menu: the open read addresses."""
    ico = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5H8a2 2 0 0 0-2 2V10l-2 2 2 2v3.5a2 2 0 0 0 2 2h1"/>'
           '<path d="M15 4.5h1a2 2 0 0 1 2 2V10l2 2-2 2v3.5a2 2 0 0 1-2 2h-1"/></svg>')
    out = []
    for path, label in (("/api/data", "Data API (JSON)"), ("/api/status", "Status (JSON)")) + tuple(getattr(app, "QUICK_LINKS", ())):
        out.append('<a href="{}" target="_blank" class="settings-row"><span class="settings-row-icon">{}</span>'
                   '<span class="settings-row-text">{}</span><span class="settings-row-arrow">↗</span></a>'.format(
                       path, ico, _esc(label)))
    return "\n".join(out)


async def _stream_file(writer, path):
    b = _cached_body(path)
    if b is not None:
        await _write_all(writer, b)
        return
    buf = bytearray(_SEND_CHUNK)
    mv = memoryview(buf)
    with open(path, "rb") as f:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            writer.write(bytes(mv[:n]))
            await writer.drain()


async def send_page(writer, p, headers):
    """Page = head.html (with navigation) + web/<file> + end. ETag: 304 if unchanged."""
    head, body_path, size, mtime, total, tag = _page(p)
    if headers.get("if-none-match") == tag:
        await _write_all(writer, "HTTP/1.0 304 Not Modified\r\nETag: {}\r\nCache-Control: no-cache\r\n"
                                 "Connection: close\r\n\r\n".format(tag))
        return
    await _write_all(writer, "HTTP/1.0 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                             "Content-Length: {}\r\nETag: {}\r\nCache-Control: no-cache\r\n"
                             "Connection: close\r\n\r\n".format(total, tag))
    await _write_all(writer, head)
    await _stream_file(writer, body_path)
    await _write_all(writer, _tail())


async def send_file(writer, content_type, path, cache="no-store"):
    size = _file_size(path)
    await _write_all(writer, "HTTP/1.0 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
                             "Cache-Control: {}\r\nConnection: close\r\n\r\n".format(content_type, size, cache))
    await _stream_file(writer, path)


_LOGIN = {}


async def _send_login(writer):
    body = _LOGIN.get("b")
    if body is None:
        with open(WEB_DIR + "/login.html", "rb") as f:
            body = _LOGIN["b"] = fill_template(f.read().decode("utf-8")).encode("utf-8")
    await send(writer, 200, "text/html; charset=utf-8", body)


_STATIC_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".png": "image/png",
                 ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml",
                 ".json": "application/json"}


_GZIP_EXT = (".css", ".js", ".svg", ".txt", ".json")


async def _send_static(writer, rel, headers=None, versioned=False):
    """Static file. Cacheable for a year with ?v=<mark> (see asset_version), otherwise by ETag.

    If there is a precompressed <file>.gz beside the file (made by copy_to_tab5.sh) and the
    browser accepts gzip, the smaller file is sent."""
    headers = headers or {}
    dot = rel.rfind(".")
    ext = rel[dot:].lower() if dot >= 0 else ""
    if not rel or ".." in rel or "\\" in rel or rel.startswith("/") or ext not in _STATIC_TYPES:
        await send(writer, 404, "text/plain", "not found")
        return
    path = WEB_DIR + "/static/" + rel
    try:
        size = _file_size(path)
    except OSError:
        await send(writer, 404, "text/plain", "not found")
        return
    enc = ""
    if ext in _GZIP_EXT and "gzip" in (headers.get("accept-encoding") or ""):
        try:
            size, path = _file_size(path + ".gz"), path + ".gz"   # copy_to_tab5.sh makes it again at every run
            enc = "Content-Encoding: gzip\r\n"
        except OSError:
            pass
    vary = "Vary: Accept-Encoding\r\n" if ext in _GZIP_EXT else ""
    if versioned or ext in (".woff2",):
        await _write_all(writer, "HTTP/1.0 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\n{}{}"
                                 "Cache-Control: public, max-age=31536000, immutable\r\n"
                                 "Connection: close\r\n\r\n".format(_STATIC_TYPES[ext], size, enc, vary))
        await _stream_file(writer, path)
        return
    tag = '"{}-{}{}"'.format(size, _file_mtime(path), "-gz" if enc else "")
    if headers.get("if-none-match") == tag:
        await _write_all(writer, "HTTP/1.0 304 Not Modified\r\nETag: {}\r\nCache-Control: no-cache\r\n{}"
                                 "Connection: close\r\n\r\n".format(tag, vary))
        return
    await _write_all(writer, "HTTP/1.0 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\nETag: {}\r\n{}{}"
                             "Cache-Control: no-cache\r\nConnection: close\r\n\r\n".format(
                                 _STATIC_TYPES[ext], size, tag, enc, vary))
    await _stream_file(writer, path)


def _max_body(path):
    """Largest request allowed; the application can allow more for its own uploads (app.MAX_BODY)."""
    route = path.split("?", 1)[0]
    return (getattr(app, "MAX_BODY", None) or {}).get(route, _MAX_BODY)


async def _read_request(reader):
    request_line = await reader.readline()
    if not request_line:
        return None, None, {}, b""
    try:
        method, path, version = request_line.decode().split(" ", 2)
    except ValueError:
        return None, None, {}, b""
    headers = {":version": version.strip()}
    while True:
        line = await reader.readline()
        if not line or line in (b"\r\n", b"\n"):
            break
        try:
            k, v = line.decode().split(":", 1)
            headers[k.strip().lower()] = v.strip()
        except ValueError:
            pass
    try:
        length = int(headers.get("content-length", 0) or 0)
    except ValueError:
        length = 0
    if method == "POST" and path.split("?", 1)[0] == "/api/logo":
        # Logo (up to ~70 KB): stream it into the file only after the login check (_receive_logo)
        headers[":stream"] = length
        return method, path, headers, b""
    if length > _max_body(path):
        raise ValueError("request body too large")
    body = await reader.readexactly(length) if length > 0 else b""
    return method, path, headers, body


def query(path):
    q = {}
    if "?" in path:
        for part in path.split("?", 1)[1].split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                q[k] = v
    return q


def json_body(body):
    try:
        d = json.loads(body or b"{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------------
# Inhalte
# ---------------------------------------------------------------------
def device_name():
    n = str((_cfg().get("general") or {}).get("name") or "").strip()
    return n or hal.hostname()


def status_payload():
    st = live_state.STATE
    net = dict(st.get("net") or {})
    try:
        import wifi_manager
        if net.get("mode") in ("ap", "sta"):
            net.update(wifi_manager.net_info(net.get("mode")))
    except Exception:
        pass
    net["lan"] = eth.info()
    stations = None
    if net.get("mode") == "ap":
        try:
            import wifi_manager
            stations = wifi_manager.station_count()
        except Exception:
            pass
    return {
        "device": app_info.SLUG,
        "app": app.status(),
        "platform": hal.BOARD.lower(),
        "board": hal.BOARD,
        "fw_version": app_info.fw_version(),
        "booting": st.get("booting", False),
        "screens": screens.active_screens(),
        "screen_titles": {n: screens.title(n) for n in screens.active_screens()},
        "net": net,
        "stations": stations,
        "wifi_mode": {"sta": "STA", "lan": "LAN"}.get(net.get("mode"), "AP"),
        "lan_ip": net.get("lan_ip"),
        "time": {"source": ntp_clock.source(), "unix": ntp_clock.unix_time(), "ntp_ok": ntp_clock.ntp_ok()},
        "web": {"https": dict(HTTPS), "user": auth.user(), "name": device_name()},
        "uptime_s": live_state.uptime_s(),
        "mem_free": hal.mem_free(),
        "perf": _perf(),
        "lan_guard": _lan_guard(),
    }


def _lan_guard():
    try:
        import lan_guard
        return dict(lan_guard.STATE, log=lan_guard.read_log()[-5:])
    except Exception:
        return None


def _perf():
    try:
        import perf
        return perf.summary()
    except Exception:
        return None


def data_payload():
    """/api/data: values of the application with a head (schema <slug>.data/1)."""
    out = {"schema": app_info.SLUG + ".data/1", "device": device_name(), "fw_version": app_info.fw_version(),
           "time": ntp_clock.unix_time()}
    out.update(app.data())
    return out


# Secrets: never hand them out through /api/config.
# Instead "<key>_set": true/false.
SECRET_KEYS = ("password", "token", "auth_pass", "priv_pass", "community", "write_community",
               "trap_community") + tuple(getattr(app, "SECRET_KEYS", ()))


def mask_secrets(o):
    """Copy without secrets; instead "<key>_set": true/false."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in SECRET_KEYS and not isinstance(v, (dict, list)):
                out[k + "_set"] = bool(v)
            else:
                out[k] = mask_secrets(v)
        return out
    if isinstance(o, list):
        return [mask_secrets(x) for x in o]
    return o


def keep_secrets(new, old):
    """Take missing secrets from the stored settings, remove "*_set"."""
    if isinstance(new, dict):
        o = old if isinstance(old, dict) else {}
        for k in SECRET_KEYS:
            new.pop(k + "_set", None)
            if k not in new and k in o and not isinstance(o[k], (dict, list)):
                new[k] = o[k]
        for k, v in new.items():
            if isinstance(v, (dict, list)):
                keep_secrets(v, o.get(k))
    elif isinstance(new, list) and isinstance(old, list):
        by_name = {x.get("name"): x for x in old if isinstance(x, dict) and x.get("name")}
        for i, x in enumerate(new):
            if isinstance(x, dict):
                ref = by_name.get(x.get("name")) if x.get("name") else (old[i] if i < len(old) else None)
                keep_secrets(x, ref)
    return new


def apply_config(clean):
    """Take over new settings (CFG in place, so that all modules see the same)."""
    if CFG is not None:
        CFG.clear()
        CFG.update(clean)
    app.apply_config(CFG if CFG is not None else clean)


def save_config(new_cfg):
    """Check, merge the running state of the application, save, take over. -> cleaned settings."""
    validate_config(new_cfg)
    app.to_config(new_cfg)
    clean = config_store.save_config(new_cfg)
    apply_config(clean)
    return clean


def _validate_theme(new_cfg):
    """Check the colour scheme of the display: known preset, colours as #RRGGBB."""
    th = (new_cfg.get("display") or {}).get("theme")
    if th is None:
        return
    if not isinstance(th, dict):
        raise ValueError("display colours: expected an object")
    preset = th.get("preset") or "standard"
    if preset != "custom" and preset not in disp_mod.THEME_PRESETS:
        raise ValueError("display colours: unknown preset '{}'".format(preset))
    th["preset"] = preset
    for role in disp_mod.THEME_ROLES:
        v = th.get(role)
        if v in (None, "") and role in disp_mod.AUTO_ROLES:
            th[role] = ""
            continue
        c = disp_mod.parse_color(v)
        if c is None:
            if preset == "custom":
                raise ValueError("display colours: '{}' is not a colour (#RRGGBB) for {}".format(v, role.replace("_", " ")))
            th.pop(role, None)
            continue
        th[role] = "#{:06X}".format(c)
    for k in list(th):
        if k != "preset" and k not in disp_mod.THEME_ROLES:
            th.pop(k)


def validate_config(new_cfg):
    if not isinstance(new_cfg, dict):
        raise ValueError("config must be a JSON object")
    _validate_theme(new_cfg)
    import wifi_manager
    static = (new_cfg.get("wifi") or {}).get("static")
    if isinstance(static, dict) and static.get("enabled") and wifi_manager.static_tuple(static) is None:
        raise ValueError("static IP: IP address, subnet mask and gateway must be valid IPv4 addresses")
    lan = new_cfg.get("lan")
    if isinstance(lan, dict):
        st = lan.get("static")
        if isinstance(st, dict) and st.get("enabled") and lan.get("enabled", True) and wifi_manager.static_tuple(st) is None:
            raise ValueError("LAN static IP: IP address, subnet mask and gateway must be valid IPv4 addresses")
        for k, lo in (("cs", 0), ("rst", -1), ("int", -1)):
            dflt = hal.LAN_PINS[k]
            try:
                v = int(lan.get(k, dflt))
            except (TypeError, ValueError):
                raise ValueError("LAN: pin {} must be a number".format(k.upper()))
            if not lo <= v <= 54:            # ESP32-P4: GPIO 0-54
                raise ValueError("LAN: pin {} must be between {} and 54".format(k.upper(), lo))
            lan[k] = v
        if (new_cfg.get("wifi") or {}).get("mode") == "off" and not lan.get("enabled", True):
            raise ValueError("WiFi off needs the LAN base - otherwise the device is not reachable")
    web = new_cfg.get("web")
    if isinstance(web, dict) and web.get("color_variant", "blue") not in config_store.COLOR_VARIANTS:
        raise ValueError("web colour variant: expected one of " + ", ".join(config_store.COLOR_VARIANTS))
    gen = new_cfg.get("general")
    if isinstance(gen, dict):
        try:
            off = float(gen.get("utc_offset", 1))
            cyc = int(gen.get("cycle_seconds", 0) or 0)
        except (TypeError, ValueError):
            raise ValueError("time zone and screen change must be numbers")
        if not -12 <= off <= 14:
            raise ValueError("time zone: -12 to 14 hours from UTC")
        if not 0 <= cyc <= 3600:
            raise ValueError("screen change: 0-3600 s")
        gen["utc_offset"] = int(off) if off == int(off) else off
        gen["cycle_seconds"] = cyc
        if gen.get("start_screen") not in screens.active_screens():
            gen["start_screen"] = "clock"
        gen["name"] = str(gen.get("name") or "").strip()[:32]
    display_lock.validate(new_cfg)
    levels.validate(new_cfg)
    tm = new_cfg.get("time")
    if isinstance(tm, dict):
        host = str(tm.get("ntp_server") or "").strip()
        if host and (len(host) > 64 or " " in host):
            raise ValueError("NTP server: host name or IP address without spaces")
        tm["ntp_server"] = host
    app.validate(new_cfg)


def _color_variant():
    v = (_cfg().get("web") or {}).get("color_variant")
    return v if v in config_store.COLOR_VARIANTS else config_store.COLOR_VARIANTS[0]


async def _wifi_scan(writer):
    import wifi_manager
    try:
        nets = await wifi_manager.scan()
        await json_response(writer, {"ok": True, "networks": [{"ssid": n, "rssi": r, "open": free} for n, r, free in nets]})
    except OSError as e:
        await json_response(writer, {"ok": False, "msg": str(e), "networks": []})


# ---------------------------------------------------------------------
# Connection, login
# ---------------------------------------------------------------------
async def _close(writer):
    if isinstance(writer, _Conn):           # send the collected output first (e.g. the answer before a restart)
        try:
            await writer.flush()
        except Exception:
            pass
        writer = writer.w
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:
        try:
            await writer.aclose()
        except Exception:
            pass


class _BufReader:
    """Reader of a connection with its own buffer: reads up to READ_CHUNK bytes at once and hands out lines
    from it. Otherwise every header line (readline) costs a pass of the loop -- with ~10 lines per
    browser request ~40-60 ms until the answer (Tab5, HTTPS). Stays over keep-alive requests."""

    def __init__(self, r):
        self.r = r
        self.buf = b""

    async def _fill(self):
        d = await self.r.read(READ_CHUNK)
        if not d:
            return False
        self.buf = self.buf + d if self.buf else d
        return True

    async def readline(self):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line, self.buf = self.buf[:i + 1], self.buf[i + 1:]
                return line
            if len(self.buf) > 8192 or not await self._fill():
                line, self.buf = self.buf, b""
                return line

    async def readexactly(self, n):
        while len(self.buf) < n:
            if not await self._fill():
                raise EOFError("connection closed")
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


class _Conn:
    """Writer of a connection with keep-alive (header "Connection: close" -> "keep-alive").
    Collects the output and sends only from SEND_FLUSH bytes on or at the end of the answer (flush): header and
    small files go out in ONE piece instead of 2 KB pieces with one pass of the loop each."""

    def __init__(self, w, secure):
        self.w = w
        self.secure = secure
        self.keep = False
        self._want = False
        self._head = None
        self._out = []
        self._n = 0

    def begin(self, headers, allow=True):
        v = headers.get(":version", "HTTP/1.0")
        c = (headers.get("connection") or "").lower()
        self._want = allow and (("keep-alive" in c) or (v == "HTTP/1.1" and "close" not in c))
        self._head = b""
        self.keep = False

    def _put(self, data):
        self._out.append(data)
        self._n += len(data)

    def write(self, data):
        if self._head is None:
            self._put(data)
            return
        self._head += data
        i = self._head.find(b"\r\n\r\n")
        if i < 0:
            return
        head, rest = self._head[:i + 4], self._head[i + 4:]
        self._head = None
        if self._want and b"Connection: close" in head and b"Transfer-Encoding" not in head and (
                b"\r\nContent-Length:" in head or head.startswith(b"HTTP/1.0 304")):
            head = head.replace(b"Connection: close", ("Connection: keep-alive\r\nKeep-Alive: timeout={}".format(
                KEEPALIVE_IDLE_S)).encode(), 1)
            if head.startswith(b"HTTP/1.0 "):
                head = b"HTTP/1.1 " + head[9:]
            self.keep = True
        self._put(head)
        if rest:
            self._put(rest)

    async def drain(self):
        if self._n >= SEND_FLUSH:
            await self.flush()

    async def flush(self):
        if self._n:
            data = self._out[0] if len(self._out) == 1 else b"".join(self._out)
            self._out = []
            self._n = 0
            self.w.write(data)
            await self.w.drain()

    def get_extra_info(self, k):
        try:
            return self.w.get_extra_info(k)
        except Exception:
            return None


def _peer(writer):
    p = writer.get_extra_info("peername")
    try:
        return str(p[0])
    except Exception:
        return str(p or "?")


def _host(headers):
    h = (headers.get("host") or "").strip()
    if h.startswith("["):
        return h.split("]", 1)[0] + "]"
    return h.split(":", 1)[0]


async def redirect(writer, location, cookie=None, status=302):
    extra = "Location: {}\r\n".format(location)
    if cookie:
        extra += "Set-Cookie: {}\r\n".format(cookie)
    await send(writer, status, "text/plain", "", extra)


def _qs(s):
    out = []
    for ch in s:
        if ch.isalpha() or ch.isdigit() or ch in "-_.~/":
            out.append(ch)
        else:
            for b in ch.encode("utf-8"):
                out.append("%{:02X}".format(b))
    return "".join(out)


async def _gate(writer, method, route, path, headers):
    """Enforce login and HTTPS. -> True = handle it, False = already answered."""
    if method == "GET" and route in OPEN_GET:
        return True
    if not writer.secure and HTTPS["active"]:
        host = _host(headers)
        if not host:
            await send(writer, 400, "text/plain", "Host header missing")
            return False
        port = "" if HTTPS["port"] == 443 else ":{}".format(HTTPS["port"])
        await redirect(writer, "https://{}{}{}".format(host, port, path), status=301 if method == "GET" else 302)
        return False
    if method == "POST":
        # Protection against requests of foreign pages (CSRF): the origin has to match the host
        origin = headers.get("origin") or ""
        if origin and origin != "null" and "://" in origin and headers.get("host") and \
                origin.split("://", 1)[1].rstrip("/") != headers["host"]:
            await json_response(writer, {"ok": False, "msg": "Request from another site refused"}, status=403)
            return False
    if route in PUBLIC_ROUTES or route.startswith("/static/"):
        return True
    tok = auth.token_from(headers)
    if auth.valid(tok):
        if auth.must_change() and route not in ("/api/password", "/api/auth"):
            if method == "GET" and not route.startswith("/api/"):
                await redirect(writer, "/login?change=1")
            else:
                await json_response(writer, {"ok": False, "msg": "Please set your own password first"}, status=403)
            return False
        # Roles: viewer reads only, operator only operates/acknowledges (app.OPERATOR_POST), admin everything
        _u, role = auth.session(tok)
        if method == "POST" and role != "admin" and route not in ("/api/login", "/logout") and \
                not (role == "operator" and route in OPERATOR_POST):
            await json_response(writer, {"ok": False, "msg": "Not allowed for your role ({})".format(role)},
                                status=403)
            return False
        if role != "admin" and method == "GET" and route in ADMIN_GET:
            await json_response(writer, {"ok": False, "msg": "Admin only"}, status=403)
            return False
        return True
    if method == "GET" and not route.startswith("/api/") and "." not in route:
        await redirect(writer, "/login?next=" + _qs(path))
    else:
        await json_response(writer, {"ok": False, "msg": "Login required"}, status=401)
    return False


def _room_for_logo(size):
    """The old and the new logo do not fit into the flash of the Tab5 together (264 KB each): then remove the old one
    first, but only if the new one fits afterwards. Raises ValueError."""
    try:
        s = os.statvfs(logo.path().rsplit("/", 1)[0])
    except (AttributeError, OSError):
        return
    free = s[0] * s[3] - 16384                           # leave some room for settings and messages
    if free >= size:
        return
    try:
        old = os.stat(logo.path())[6]
    except OSError:
        old = 0
    if free + old < size:
        raise ValueError("Not enough free memory on the device for this logo")
    os.remove(logo.path())


async def _receive_logo(reader, headers, secure=False):
    """Logo from the browser: packed (LGP1, logo.unpack) or a finished BMP. Over HTTPS at most
    logo.UPLOAD_MAX_TLS bytes (receiving more over TLS stopped the Tab5). First receive it completely,
    then write the BMP in 4 KB pieces to logo.bmp.tmp (pause for the event loop per piece),
    check it and replace the old logo."""
    length = int(headers.get(":stream") or 0)
    headers[":stream"] = 0
    limit = logo.UPLOAD_MAX_TLS if secure else logo.MAX_BYTES
    if not 10 <= length <= limit:
        raise ValueError("logo upload too small or too large ({} bytes, max {}) - reload the page".format(length, limit))
    data = await reader.readexactly(length)
    if data[:4] == logo.PACK_MAGIC:
        bmp = None
        for bmp in logo.unpack_steps(data):
            await asyncio.sleep(0)
    elif data[:2] == b"BM":
        bmp = data
    else:
        raise ValueError("not a BMP or packed logo")
    del data
    inf = logo.parse_header(bmp)                         # check before anything is written: gives the exact error message
    if len(bmp) < inf["offset"] + inf["row_bytes"] * inf["h"]:
        raise ValueError("BMP data incomplete")
    inf["bytes"] = len(bmp)
    tmp = logo.path() + ".tmp"
    _room_for_logo(len(bmp))
    mv = memoryview(bmp)
    try:
        with open(tmp, "wb") as f:
            for i in range(0, len(bmp), 4096):
                f.write(mv[i:i + 4096])
                await asyncio.sleep(0)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        logo.changed()                                   # the old logo may be gone: show what there is
        raise ValueError("Not enough free memory on the device for this logo")
    del mv, bmp
    try:
        os.remove(logo.path())
    except OSError:
        pass
    os.rename(tmp, logo.path())
    logo.changed()
    return inf


async def _api_login(writer, body):
    d = json_body(body)
    addr = _peer(writer)
    ok, msg, user, role = auth.verify(d.get("user"), d.get("password"), addr)
    if not ok:
        print("login failed from", addr)
        await json_response(writer, {"ok": False, "msg": msg}, status=429 if auth.locked_s(addr) else 401)
        return
    tok = auth.login(addr, user, role)
    await send(writer, 200, "application/json", json.dumps({"ok": True, "must_change": auth.must_change()}),
               "Set-Cookie: {}\r\n".format(auth.cookie(tok, writer.secure)))


def _page_for(route):
    for p in pages():
        if route == p["path"] or route in p.get("aliases", ()):
            return p
    return None


# ---------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------
async def _serve(reader, writer, method, path, headers, body):
    try:
        route = path.split("?", 1)[0]
        if not await _gate(writer, method, route, path, headers):
            return
        q = query(path)
        page = _page_for(route) if method == "GET" else None

        if page is not None:
            await send_page(writer, page, headers)
        elif method == "GET" and route == "/login":
            await _send_login(writer)
        elif method == "POST" and route == "/api/login":
            await _api_login(writer, body)
        elif route == "/logout":
            auth.logout(auth.token_from(headers))
            await redirect(writer, "/login", auth.cookie("", writer.secure, 0))
        elif method == "GET" and route == "/api/auth":
            me, role = auth.session(auth.token_from(headers))
            await json_response(writer, {"user": auth.user(), "me": me, "role": role, "must_change": auth.must_change(),
                                         "https": dict(HTTPS), "secure": writer.secure})
        elif method == "POST" and route == "/api/password":
            d = json_body(body)
            ok, msg = auth.change(d.get("current"), d.get("user"), d.get("password"), _peer(writer))
            if ok:
                auth.logout_all(keep=auth.token_from(headers))
            await json_response(writer, {"ok": ok, "msg": msg, "user": auth.user()}, status=200 if ok else 400)

        elif method == "GET" and route == "/api/users":
            await json_response(writer, {"users": auth.users()})
        elif method == "POST" and route == "/api/users":
            d = json_body(body)
            if d.get("delete"):
                ok, msg = auth.delete_user(str(d.get("user") or ""))
            else:
                ok, msg = auth.set_user(d.get("user"), d.get("password"), d.get("role"))
            await json_response(writer, {"ok": ok, "msg": msg, "users": auth.users()}, status=200 if ok else 400)
        elif method == "GET" and route == "/api/data":
            await json_response(writer, data_payload())
        elif method == "GET" and route == "/api/status":
            await json_response(writer, status_payload())
        elif method == "GET" and route == "/api/logo":
            inf = logo.info()
            out = {"present": bool(inf), "max_w": logo.MAX_W, "max_h": logo.MAX_H, "top_area": logo.TOP_AREA,
                   "max_upload": logo.UPLOAD_MAX_TLS if writer.secure else logo.MAX_BYTES,
                   "screen_w": 1280, "screen_h": 720, "clock": screens.CLOCK}
            if inf:
                out.update({"w": inf["w"], "h": inf["h"], "bytes": inf["bytes"], "included": bool(inf.get("default"))})
            await json_response(writer, out)
        elif method == "GET" and route == "/logo.bmp":
            inf = logo.info_cached()
            if inf and inf.get("default"):
                await send(writer, 200, "image/bmp", logo.default_bytes())
            elif inf:
                await send_file(writer, "image/bmp", logo.path())
            else:
                await send(writer, 404, "text/plain", "No logo")
        elif method == "POST" and route == "/api/logo":
            try:
                inf = await _receive_logo(reader, headers, writer.secure)
                await json_response(writer, {"ok": True, "w": inf["w"], "h": inf["h"], "bytes": inf["bytes"]})
            except Exception as e:
                await json_response(writer, {"ok": False, "msg": str(e)}, status=400)
        elif method == "POST" and route == "/api/logo-delete":
            try:
                os.remove(logo.path())
            except OSError:
                pass
            for _ in logo.default_steps():               # the logo that comes with the program is shown again
                await asyncio.sleep(0)
            logo.changed()
            await json_response(writer, {"ok": True})
        elif method == "GET" and route == "/api/display-themes":
            await json_response(writer, {"roles": list(disp_mod.THEME_ROLES), "presets": disp_mod.THEME_PRESETS})
        elif method == "GET" and route == "/api/config":
            await json_response(writer, mask_secrets(_cfg()))
        elif method == "POST" and route == "/api/config":
            try:
                clean = save_config(keep_secrets(json.loads(body), _cfg()))
                await json_response(writer, {"ok": True, "config": mask_secrets(clean)})
            except Exception as e:
                await json_response(writer, {"ok": False, "msg": str(e)}, status=400)
        elif method == "GET" and route == "/ui.js":
            # set theme (browser) and colour variant (server) before the page is drawn
            await send(writer, 200, "text/javascript; charset=utf-8",
                       "(() => { const g = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };\n"
                       "  const d = document.documentElement;\n"
                       "  d.dataset.theme = g('oxinonTheme') || 'dark';\n"
                       "  d.dataset.width = g('oxinonWidth') === 'fixed' ? 'fixed' : 'full';\n"
                       "  const z = parseFloat(g('oxinonZoom')); if (z >= 1 && z <= 1.5) d.style.setProperty('--ui-zoom', z);\n"
                       "  d.dataset.accent = %s; })();\n" % json.dumps(_color_variant()))
        elif method == "POST" and route == "/api/web":
            try:
                v = json_body(body).get("color_variant")
                if v not in config_store.COLOR_VARIANTS:
                    raise ValueError("color_variant: expected one of " + ", ".join(config_store.COLOR_VARIANTS))
                cfg = _cfg()
                cfg.setdefault("web", {})["color_variant"] = v
                if save_now:
                    save_now()
                await json_response(writer, {"ok": True, "color_variant": v})
            except Exception as e:
                await json_response(writer, {"ok": False, "msg": str(e)}, status=400)
        elif method == "GET" and route.startswith("/static/"):
            await _send_static(writer, route[len("/static/"):], headers, "v" in q)
        elif route in ("/api/lock", "/api/levels") and method in ("GET", "POST"):
            part = display_lock if route == "/api/lock" else levels
            if method == "POST":
                try:
                    part.change(_cfg(), json_body(body), save_now)
                except ValueError as e:
                    await json_response(writer, {"ok": False, "msg": str(e)}, status=400)
                    return
            await json_response(writer, dict(part.to_json(_cfg()), ok=True))
        elif method == "POST" and route == "/api/time":
            try:
                data = json_body(body)
                unix_s = int(data.get("unix_ms", 0)) // 1000
                if unix_s < 1700000000:
                    raise ValueError("implausible time")
                was_set = ntp_clock.set_from_unix(unix_s, "browser", max_drift_s=2 if data.get("force") else 60)
                await json_response(writer, {"ok": True, "set": was_set, "source": ntp_clock.source()})
            except Exception as e:
                await json_response(writer, {"ok": False, "msg": str(e)}, status=400)
        elif method == "GET" and route == "/api/wifi-scan":
            try:
                await _wifi_scan(writer)
            except ImportError:
                await json_response(writer, {"ok": False, "msg": "no WiFi on this platform", "networks": []})
        elif method == "POST" and route == "/api/restart":
            if save_now:
                try:
                    save_now()
                except Exception as e:
                    print("save before restart:", repr(e))
            await json_response(writer, {"ok": True})
            await _close(writer)
            await hal.sleep_ms(500)
            hal.reset()
        elif not await app.route(method, route, q, body, writer, headers):
            await send(writer, 404, "text/plain", "Not found")
    except Exception as e:
        writer.keep = False
        try:
            await send(writer, 500, "text/plain", "Server error: {}".format(e))
        except Exception:
            pass


async def handle_client(reader, writer, secure=False):
    perf.begin("web_tls" if secure else "web")
    conn = _Conn(writer, secure)
    reader = _BufReader(reader)
    try:
        for n in range(KEEPALIVE_MAX):
            try:
                if secure and n == 0:
                    # The TLS handshake is part of the first read and calculates in one go (EC key, ~40-80 ms). If the
                    # browser loads 6 files in parallel, 6 handshakes ran in one pass of the loop: stalls of
                    # 130-230 ms. So one after the other (at most TLS_GATE_S per connection).
                    async with _TLS_GATE:
                        req = await asyncio.wait_for(_read_request(reader), TLS_GATE_S)
                    await asyncio.sleep(0)
                else:
                    req = await asyncio.wait_for(_read_request(reader), KEEPALIVE_IDLE_S if n else FIRST_REQUEST_S)
            except Exception:
                break
            method, path, headers, body = req
            perf.begin(path)
            if method is None:
                break
            conn.begin(headers, n + 1 < KEEPALIVE_MAX)
            try:
                await _serve(reader, conn, method, path, headers, body)
            finally:
                try:
                    await conn.flush()
                except Exception:
                    conn.keep = False
            if not conn.keep or headers.get(":stream"):
                break                       # upload not read (e.g. without login) -> close the connection
    finally:
        await _close(writer)


async def handle_tls(reader, writer):
    await handle_client(reader, writer, True)


async def handle_plain(reader, writer):
    await handle_client(reader, writer, False)


def _tls_context():
    try:
        import ssl
    except ImportError:
        return None, "this firmware has no ssl module"
    if not hasattr(ssl, "SSLContext"):
        return None, "this firmware is too old for HTTPS (needs UIFlow2 2.4 / MicroPython 1.23 or newer)"
    found = False
    last = ""
    for cert, key in (("cert.der", "key.der"), ("cert.pem", "key.pem")):
        cp, kp = config_store.path("tls/" + cert), config_store.path("tls/" + key)
        try:
            os.stat(cp)
            os.stat(kp)
        except OSError:
            continue
        found = True
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cp, kp)
            return ctx, None
        except Exception as e:
            last = repr(e)
    if not found:
        return None, "no certificate in /flash/tls - run copy_to_tab5.sh (it makes one)"
    return None, "certificate cannot be loaded: " + last


async def start(port=80, host="0.0.0.0", https_port=443):
    gc.collect()
    asset_version()     # once at the start (~25 calls of stat), not at the first request
    HTTPS.update(active=False, port=https_port, msg="")
    web = _cfg().get("web") or {}
    if web.get("https", True):
        ctx, why = _tls_context()
        if ctx is None:
            HTTPS["msg"] = why
            print("HTTPS off:", why)
        else:
            try:
                await asyncio.start_server(handle_tls, host, https_port, backlog=LISTEN_BACKLOG, ssl=ctx)
                HTTPS["active"] = True
            except TypeError:
                HTTPS["msg"] = "this firmware cannot run an HTTPS server (needs UIFlow2 2.4 / MicroPython 1.23 or newer)"
                print("HTTPS off:", HTTPS["msg"])
            except Exception as e:
                HTTPS["msg"] = "HTTPS server could not start: {!r}".format(e)
                print("HTTPS off:", HTTPS["msg"])
    else:
        HTTPS["msg"] = "switched off in the settings"
    gc.collect()
    return await asyncio.start_server(handle_plain, host, port, backlog=LISTEN_BACKLOG)
