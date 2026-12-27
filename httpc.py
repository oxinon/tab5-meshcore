"""
Minimal non-blocking HTTP/1.0 client (GET and POST), for own requests of the application
(e.g. values from another device) without blocking the loop.

Written on purpose instead of using requests/urequests:
  - requests blocks -- a server that is not reachable would freeze display and
    web server for the whole timeout;
  - asyncio.open_connection() + wait_for() loses the socket on the ESP32 at a
    timeout (it is never closed).
  Here the socket is always closed in finally.

Names are resolved by ntp_clock.lookup() with an own DNS request (getaddrinfo
blocks up to ~10 s with a name); no DNS with an IP address.

https (get_json): non-blocking handshake in small steps, measured on the Tab5 at most ~35 ms in one go
(depending on the certificate of the server also 290 ms). Only one TLS connection at a time. Without roots the
certificate is NOT checked: so only for public data, never for credentials. Keep max_bytes small: more than 64 KB
over TLS have stopped the Tab5 completely; large answers only with stream() (in pieces, with pauses, checked certificate).
"""

import errno
import json
import select
import socket
import ssl
import time

import hal
import ntp_clock

if hasattr(time, "ticks_ms"):
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
    ticks_add = time.ticks_add
else:  # CPython
    def ticks_ms():
        return int(time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b

_EINPROGRESS = (115, 119, getattr(errno, "EINPROGRESS", 115))
_EAGAIN = (11, getattr(errno, "EAGAIN", 11))
_ETIMEDOUT = getattr(errno, "ETIMEDOUT", 110)
_POLLERR = getattr(select, "POLLERR", 8)
_POLLHUP = getattr(select, "POLLHUP", 16)


LAST_OK = [None]             # ticks_ms of the last complete answer (of any source)


def last_ok_age_s():
    """Seconds since the last answer of a source or None (none yet). For lan_guard."""
    if LAST_OK[0] is None:
        return None
    ms = ticks_diff(ticks_ms(), LAST_OK[0])
    return ms // 1000 if ms >= 0 else None        # ticks_ms overflows after ~12 days


MAX_TLS_BYTES = 32768
CERT_BAD = "certificate of the server is not valid"
_TLS_LOCK = hal.asyncio.Lock()
_WANT = tuple(getattr(ssl, n) for n in ("SSLWantReadError", "SSLWantWriteError") if hasattr(ssl, n))    # CPython only


class _Tls:
    """TLS over a non-blocking socket: send/recv raise EAGAIN while nothing is possible yet."""

    def __init__(self, s, host, roots=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if roots:                                             # chain, validity and name have to be right
            ctx.verify_mode = ssl.CERT_REQUIRED
            for der in roots:
                ctx.load_verify_locations(cadata=der)
        else:
            if hasattr(ctx, "check_hostname"):                # CPython only
                ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        self.w = ctx.wrap_socket(s, server_hostname=host, do_handshake_on_connect=False)
        self.hs = getattr(self.w, "do_handshake", None)      # MicroPython: the handshake runs within write/read

    def _do(self, f, *a):
        try:
            if self.hs:
                self.hs()
                self.hs = None
            r = f(*a)
        except _WANT:
            r = None
        except (OSError, ValueError) as e:                    # MicroPython: ValueError with a text of several lines
            if "certificate" in str(e).lower():
                raise OSError(CERT_BAD)
            raise
        if r is None:
            raise OSError(_EAGAIN[0])
        return r

    def send(self, b):
        return self._do(self.w.write, b)

    def recv(self, n):
        return self._do(self.w.read, n)

    def close(self):
        self.w.close()


class HTTPError(OSError):
    pass


def clean_host(h):
    """'http://192.168.1.5/api/status' -> '192.168.1.5' (the port stays: 'x:8080')."""
    h = str(h or "").strip()
    if "://" in h:
        h = h.split("://", 1)[1]
    return h.split("/", 1)[0].strip()


def split_url(url):
    """'http://host:port/path?q' -> (host, port, path). Raises ValueError."""
    u = str(url or "").strip()
    if not u:
        raise ValueError("no address")
    if "://" in u:
        scheme, u = u.split("://", 1)
        scheme = scheme.lower()
    else:
        scheme = "http"
    if scheme == "https":
        raise ValueError("https is not supported - use http://")
    if scheme != "http":
        raise ValueError("not an http address: {}".format(url))
    if "/" in u:
        hostport, path = u.split("/", 1)
        path = "/" + path
    else:
        hostport, path = u, "/"
    port = 80
    host = hostport
    if ":" in hostport:
        host, p = hostport.rsplit(":", 1)
        port = int(p)
    if not host:
        raise ValueError("no host in {}".format(url))
    return host, port, path


async def _wait_ready(poller, mask, deadline):
    while True:
        for item in poller.poll(0):
            ev = item[1]
            if ev & (mask | _POLLERR | _POLLHUP):
                return ev
        if ticks_diff(deadline, ticks_ms()) <= 0:
            raise OSError(_ETIMEDOUT)
        await hal.sleep_ms(15)


def _dechunk(body):
    out = b""
    while body:
        i = body.find(b"\r\n")
        if i < 0:
            break
        try:
            n = int(body[:i].split(b";")[0].strip(), 16)
        except ValueError:
            break
        if n == 0:
            break
        out += body[i + 2:i + 2 + n]
        body = body[i + 2 + n + 2:]
    return out


def parse_response(raw, want_headers=False):
    """-> (status_code, body_bytes) or with want_headers (status, body, {name_lower: value}).
    Raises ValueError on garbage."""
    i = raw.find(b"\r\n\r\n")
    sep = 4
    if i < 0:
        i = raw.find(b"\n\n")
        sep = 2
    if i < 0:
        raise ValueError("no HTTP header")
    head = raw[:i].decode()
    body = raw[i + sep:]
    lines = head.split("\n")
    parts = lines[0].split()
    if len(parts) < 2 or not parts[0].startswith("HTTP/"):
        raise ValueError("bad status line")
    status = int(parts[1])
    hdr = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip().lower()
            hdr[k] = v.strip()
            if k == "transfer-encoding" and "chunked" in v.lower():
                body = _dechunk(body)
    return (status, body, hdr) if want_headers else (status, body)


def _content_length(raw):
    i = raw.find(b"\r\n\r\n")
    if i < 0:
        return None, None
    for line in raw[:i].split(b"\r\n")[1:]:
        if line.lower().startswith(b"content-length:"):
            try:
                return i + 4, int(line.split(b":", 1)[1].strip())
            except ValueError:
                return None, None
    return None, None


async def request(method, host, port, path, body=None, headers=None, timeout_ms=3000, max_bytes=16384,
                  want_headers=False, tls=False, until=None):
    """One request -> (status, body_bytes). Raises OSError/ValueError.
    until=(mark, ..., n): stop reading as soon as one of the marks was there n times or max_bytes is reached."""
    if tls:
        async with _TLS_LOCK:                    # waiting time does not count towards the time limit
            return await _request(method, host, port, path, body, headers, timeout_ms, min(max_bytes, MAX_TLS_BYTES),
                                  want_headers, True, until)
    return await _request(method, host, port, path, body, headers, timeout_ms, max_bytes, want_headers, False, until)


async def _request(method, host, port, path, body, headers, timeout_ms, max_bytes, want_headers, tls, until, sink=None, roots=None):
    deadline = ticks_add(ticks_ms(), int(timeout_ms))
    try:
        ip = await ntp_clock.lookup(host, None, min(2000, int(timeout_ms)))
    except OSError as e:
        raise OSError("name not resolved: {} ({})".format(host, e))
    addr = socket.getaddrinfo(ip, port)[0][-1]       # IP address: without DNS, at once
    c = s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setblocking(False)
        try:
            s.connect(addr)
        except OSError as e:
            if e.args[0] not in _EINPROGRESS:
                raise
        poller = select.poll()
        poller.register(s, select.POLLOUT)
        ev = await _wait_ready(poller, select.POLLOUT, deadline)
        if ev & (_POLLERR | _POLLHUP):
            raise OSError("connection refused")

        if tls:
            c = _Tls(s, host, roots)
            await hal.sleep_ms(0)
        if isinstance(body, str):
            body = body.encode()
        headers = dict(headers or {})
        hdr = "{} {} HTTP/1.0\r\nHost: {}\r\nConnection: close\r\nUser-Agent: {}\r\n".format(
            method, path, host if port == (443 if tls else 80) else "{}:{}".format(host, port),
            headers.pop("User-Agent", "MicroPython"))
        for k, v in headers.items():
            hdr += "{}: {}\r\n".format(k, v)
        if body is not None:
            hdr += "Content-Length: {}\r\n".format(len(body))
        req = hdr.encode() + b"\r\n" + (body or b"")
        mv = memoryview(req)
        sent = 0
        while sent < len(req):
            try:
                n = c.send(mv[sent:sent + 1460])
                sent += n or 0
            except OSError as e:
                if e.args[0] not in _EAGAIN:
                    raise
            if sent < len(req):
                if tls:
                    await _tls_pause(deadline)
                else:
                    await _wait_ready(poller, select.POLLOUT, deadline)

        if not tls:
            poller.modify(s, select.POLLIN)
        raw = b""
        got = None                               # with sink: bytes of the content already handed on
        while True:
            if not tls:
                await _wait_ready(poller, select.POLLIN, deadline)
            try:
                chunk = c.recv(1024)
            except OSError as e:
                if e.args[0] in _EAGAIN:
                    if tls:                      # no poll: data may already be decrypted in the buffer
                        await _tls_pause(deadline)
                    continue
                if raw:  # the other side has closed hard, but the data is there
                    break
                raise
            if not chunk:
                break
            if got is not None:
                got += len(chunk)
                if got > max_bytes:
                    raise ValueError("response too large")
                await sink(chunk)
                await hal.sleep_ms(2)            # display, web and WiFi in between
                continue
            raw += chunk
            if sink and b"\r\n\r\n" in raw:
                status, rest, hdr = parse_response(raw, True)
                if status == 200:
                    if "chunked" in hdr.get("transfer-encoding", "").lower():
                        raise ValueError("chunked answer not supported")
                    raw, got = raw[:raw.find(b"\r\n\r\n") + 4], len(rest)
                    if rest:
                        await sink(rest)
                    continue
            if until and (len(raw) >= max_bytes or any(raw.count(m) >= until[-1] for m in until[:-1])):
                break
            if len(raw) > max_bytes:
                raise ValueError("response too large")
            # Server keeps the connection open despite "Connection: close"?
            # Then stop after Content-Length instead of waiting for the timeout.
            start, cl = _content_length(raw)
            if cl is not None and len(raw) - start >= cl:
                break
        res = parse_response(raw, want_headers)
        LAST_OK[0] = ticks_ms()
        return res
    except OSError:
        ntp_clock.forget(host)          # resolve again next time (server has moved?)
        raise
    finally:
        for x in ((c, s) if c is not s else (s,)):
            try:
                x.close()
            except Exception:
                pass


async def _tls_pause(deadline):
    if ticks_diff(deadline, ticks_ms()) <= 0:
        raise OSError(_ETIMEDOUT)
    await hal.sleep_ms(8)


async def http_get(host, path="/", timeout_ms=3000, max_bytes=16384):
    """GET http://host[:port]/path -> (status, body_bytes)."""
    host = clean_host(host)
    port = 80
    if ":" in host:
        host, p = host.rsplit(":", 1)
        port = int(p)
    return await request("GET", host, port, path, None, {"Accept": "application/json"}, timeout_ms, max_bytes)


def _split(url):
    """-> (tls, host, port, path)"""
    tls = str(url).startswith("https://")
    host, port, path = split_url("http://" + url[8:] if tls else url)
    return tls, host, 443 if tls and port == 80 else port, path


async def get_bytes(url, timeout_ms=5000, max_bytes=16384, headers=None, until=None):
    """GET url -> bytes, follows up to 3 redirects. until: see request."""
    for _ in range(4):
        tls, host, port, path = _split(url)
        status, body, hdr = await request("GET", host, port, path, None, headers, timeout_ms, max_bytes, True, tls, until)
        if status not in (301, 302, 303, 307, 308):
            break
        loc = hdr.get("location", "")
        url = loc if "://" in loc else "{}://{}:{}{}".format("https" if tls else "http", host, port, loc)
    if status != 200:
        raise HTTPError("HTTP {}".format(status))
    return body


async def stream(url, sink, roots, timeout_ms=90000, max_bytes=4194304, headers=None):
    """GET an https url with a checked certificate; the content goes in pieces to await sink(bytes), nothing is collected.
    Error messages never contain the address (it may be secret). Redirects: error."""
    tls, host, port, path = _split(url)
    if not tls or not roots:
        raise ValueError("https with a checked certificate is needed")
    async with _TLS_LOCK:
        status = (await _request("GET", host, port, path, None, headers, timeout_ms, max_bytes, True, True, None, sink, roots))[0]
    if status != 200:
        raise HTTPError("HTTP {}".format(status))


async def get_json(url, timeout_ms=5000, max_bytes=16384, headers=None):
    """GET url -> dict/list. Raises HTTPError/OSError/ValueError with a readable message."""
    tls, host, port, path = _split(url)
    h = {"Accept": "application/json"}
    h.update(headers or {})
    status, body = await request("GET", host, port, path, None, h, timeout_ms, max_bytes, tls=tls)
    if status != 200:
        raise HTTPError("HTTP {}".format(status))
    try:
        return json.loads(body)
    except ValueError:
        raise ValueError("answer is not JSON")


async def post(url, body, headers=None, timeout_ms=8000, want_headers=False):
    """POST url -> (status, body_bytes), with want_headers also the headers of the answer."""
    host, port, path = split_url(url)
    return await request("POST", host, port, path, body, headers, timeout_ms, 4096, want_headers)


def describe(e):
    """Short, understandable cause of an error for web interface and log."""
    if isinstance(e, OSError) and e.args:
        code = e.args[0]
        if code == _ETIMEDOUT or code == 116:
            return "timeout - device off or not reachable"
        if code in (111, 104):
            return "connection refused - wrong port?"
        if code in (113, 101, 118):
            return "network/host unreachable"
        if code in (-2, -202, 202, -3):
            return "name not resolved - use the IP address"
        if isinstance(code, str):
            return code
    if isinstance(e, ValueError) and "JSON" in str(e):
        return "answer is not JSON - wrong path?"
    msg = str(e)
    return "{}: {}".format(e.__class__.__name__, msg) if msg else e.__class__.__name__
