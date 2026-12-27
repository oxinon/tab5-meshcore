"""Read a request in one go (_BufReader) and send the answer collected (_Conn) -- fewer passes
of the loop per HTTPS request."""
import asyncio

import webserver


class _R:
    def __init__(self, parts):
        self.parts = list(parts)
        self.reads = 0

    async def read(self, n):
        self.reads += 1
        if not self.parts:
            return b""
        p = self.parts.pop(0)
        if len(p) > n:
            self.parts.insert(0, p[n:])
            p = p[:n]
        return p


class _W:
    def __init__(self):
        self.writes = []
        self.drains = 0

    def write(self, d):
        self.writes.append(bytes(d))

    async def drain(self):
        self.drains += 1


def test_request_in_one_read_and_keepalive_leftover():
    req = (b"GET /a HTTP/1.1\r\nHost: x\r\nAccept: */*\r\nConnection: keep-alive\r\n\r\n"
           b"POST /b HTTP/1.1\r\nContent-Length: 5\r\n\r\nhello")
    raw = _R([req])
    r = webserver._BufReader(raw)
    m, p, h, b = asyncio.run(webserver._read_request(r))
    assert (m, p, h["connection"], b) == ("GET", "/a", "keep-alive", b"")
    m, p, h, b = asyncio.run(webserver._read_request(r))
    assert (m, p, b) == ("POST", "/b", b"hello") and raw.reads == 1     # all from ONE read


def test_split_across_reads_and_eof():
    r = webserver._BufReader(_R([b"GET /x HT", b"TP/1.1\r\nA: 1\r", b"\n\r\n"]))
    m, p, h, b = asyncio.run(webserver._read_request(r))
    assert (m, p, h["a"]) == ("GET", "/x", "1")
    assert asyncio.run(webserver._read_request(r))[0] is None           # connection closed


def test_response_coalesced_into_one_write():
    w = _W()
    c = webserver._Conn(w, True)
    c.begin({":version": "HTTP/1.1"})

    async def go():
        await webserver.send(c, 200, "text/plain", "x" * 3000)          # head + 2 pieces
        await c.flush()
    asyncio.run(go())
    assert len(w.writes) == 1 and w.drains == 1 and c.keep
    assert w.writes[0].startswith(b"HTTP/1.1 200") and w.writes[0].endswith(b"x" * 3000)


def test_large_response_flushes_in_8k_pieces():
    w = _W()
    c = webserver._Conn(w, True)
    c.begin({":version": "HTTP/1.0"})

    async def go():
        await webserver.send(c, 200, "text/plain", b"y" * 40000)
        await c.flush()
    asyncio.run(go())
    assert sum(len(x) for x in w.writes) > 40000 and 4 <= len(w.writes) <= 6


def test_static_served_from_ram_after_first_time(monkeypatch):
    """Web files: os.stat and content only the first time (Tab5: one stat on /flash ~10 ms)."""
    import os
    webserver._STAT.clear(); webserver._BODY.clear(); webserver._BODY_N[0] = 0
    calls = []
    real = os.stat
    monkeypatch.setattr(webserver.os, "stat", lambda p: calls.append(p) or real(p))

    def get():
        w = _W()
        c = webserver._Conn(w, True)
        c.begin({":version": "HTTP/1.1"})

        async def go():
            await webserver._send_static(c, "hub.css", {"accept-encoding": "gzip"})
            await c.flush()
        asyncio.run(go())
        return b"".join(w.writes)
    a = get()
    n = len(calls)
    b = get()
    assert a == b and a.startswith(b"HTTP/1.1 200") and n >= 1 and len(calls) == n
    assert any(p.endswith("hub.css") or p.endswith("hub.css.gz") for p in webserver._BODY)
