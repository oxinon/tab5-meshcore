"""Simulated tile server: plain HTTP/1.1, several requests per connection, chunked like the real one. pattern(z, x, y) -> PNG"""
import asyncio

DUMMY = b"\x89PNG" + bytes(3000)            # not a real picture: enough where nothing decodes it


class Server:
    def __init__(self, tile=None):
        self.tile = tile or (lambda z, x, y: DUMMY)
        self.asked, self.connections, self.port = [], 0, 0
        self.status, self.close_after, self.delay = 200, 0, 0

    async def _client(self, r, w):
        self.connections += 1
        n = 0
        try:
            while True:
                line = await r.readline()
                if not line:
                    break
                head = [line]
                while (await r.readline()).strip():
                    pass
                z, y, x = [int(p) for p in head[0].split()[1].decode().replace(".png", "").strip("/").split("/")[-3:]]
                self.asked.append((z, x, y))
                n += 1
                if self.delay:
                    await asyncio.sleep(self.delay)
                body = self.tile(z, x, y) if self.status == 200 else b"no"
                last = self.close_after and n >= self.close_after
                w.write("HTTP/1.1 {} X\r\nTransfer-Encoding: chunked\r\nConnection: {}\r\n\r\n".format(self.status, "close" if last else "keep-alive").encode())
                for i in range(0, len(body), 700):
                    part = body[i:i + 700]
                    w.write("{:x}\r\n".format(len(part)).encode() + part + b"\r\n")
                w.write(b"0\r\n\r\n")
                await w.drain()
                if last:
                    break
        except OSError:
            pass
        w.close()


async def start(tile=None, port=5059):
    """port 0 (CPython only) = any free one"""
    s = Server(tile)
    s.server = await asyncio.start_server(s._client, "127.0.0.1", port)
    s.port = port or s.server.sockets[0].getsockname()[1]
    return s
