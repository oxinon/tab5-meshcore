"""Helpers for the tests: requests to the web server without a network (dummy reader/writer)."""
import asyncio
import json


class W:
    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += bytes(b)

    async def drain(self):
        pass

    def close(self):
        pass

    async def wait_closed(self):
        pass

    def get_extra_info(self, k):
        return ("10.0.0.9", 50000) if k == "peername" else None


class R:
    def __init__(self, raw):
        self.buf = raw

    async def readline(self):
        i = self.buf.find(b"\n")
        if i < 0:
            d, self.buf = self.buf, b""
            return d
        d, self.buf = self.buf[:i + 1], self.buf[i + 1:]
        return d

    async def readexactly(self, n):
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    async def read(self, n=-1):
        return await self.readexactly(len(self.buf) if n < 0 else n)


def request(method, path, extra="", body=None, secure=True):
    """-> (status, header text, body bytes). body: JSON object or bytes (raw)."""
    import webserver
    if isinstance(body, (bytes, bytearray)):
        raw, ctype = bytes(body), "application/octet-stream"
    else:
        raw, ctype = (b"" if body is None else json.dumps(body).encode()), "application/json"
    h = "{} {} HTTP/1.0\r\nHost: dev.local\r\n{}".format(method, path, extra)
    if body is not None:
        h += "Content-Type: {}\r\nContent-Length: {}\r\n".format(ctype, len(raw))
    w = W()
    asyncio.run(webserver.handle_client(R((h + "\r\n").encode() + raw), w, secure))
    head, _, rest = w.data.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    return status, head.decode(), rest
