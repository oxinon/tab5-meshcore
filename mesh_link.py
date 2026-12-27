"""
TCP connection to the MeshCore node: sends one command at a time and hands over what the node reports by itself.
Never blocks: the socket is polled, everything else runs in between.
"""

import asyncio
import select
import socket

import hal
import httpc
import mesh_proto as P
import ntp_clock
from hal import ticks_add, ticks_diff, ticks_ms

CONNECT_MS = 10000
ANSWER_MS = 5000


class LinkError(Exception):
    pass


class Timeout(LinkError):
    pass


class Link:
    def __init__(self, on_push):
        """on_push(frame): notifications (first byte from 0x80) and received messages"""
        self.on_push = on_push
        self.sock = None
        self.closed_by_node = False
        self._lock = asyncio.Lock()
        self._want = None               # codes that finish the command in flight
        self._item = None               # function for the parts of a list
        self._answer = None
        self._last = 0

    @property
    def alive(self):
        return self.sock is not None

    async def open(self, host, port, timeout_ms=CONNECT_MS):
        deadline = ticks_add(ticks_ms(), timeout_ms)
        try:
            ip = await ntp_clock.lookup(host, None, 2000)
        except OSError:
            raise LinkError("name not resolved - use the IP address")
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
            ev = await httpc._wait_ready(poller, select.POLLOUT, deadline)
            if ev & (httpc._POLLERR | httpc._POLLHUP):
                raise LinkError("connection refused - wrong port, or no WiFi companion firmware")
        except OSError as e:
            s.close()
            raise LinkError(httpc.describe(e))
        except BaseException:           # LinkError and cancelling
            s.close()
            raise
        self.sock = s

    def close(self):
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass

    async def receive(self):
        """Task: reads until the connection ends."""
        s = self.sock
        parser = P.Parser()
        poller = select.poll()
        poller.register(s, select.POLLIN)
        while self.sock is s:
            data = None
            for item in poller.poll(0):
                if item[1] & (select.POLLIN | httpc._POLLERR | httpc._POLLHUP):
                    try:
                        data = s.recv(1024)
                    except OSError as e:
                        if e.args[0] not in httpc._EAGAIN:
                            data = b""
            if data is None:
                await hal.sleep_ms(15)
                continue
            if not data:
                if self.sock is s:
                    self.closed_by_node = True
                    self.close()
                return
            for frame in parser.feed(data):
                self._dispatch(frame)
            await hal.sleep_ms(2)

    def _dispatch(self, frame):
        code = frame[0]
        httpc.LAST_OK[0] = ticks_ms()                       # sign of life for lan_guard
        if code < 0x80:
            self._last = ticks_ms()
        # Messages are handed over even if nobody waits for them (late answer): the node gives them out only once
        if code >= 0x80 or code in P.MESSAGES:
            try:
                self.on_push(frame)
            except Exception as e:
                print("mesh: frame", code, repr(e))
        if code >= 0x80 or self._want is None:
            return
        if code in self._want:
            self._want = None
            self._answer = frame
        elif self._item is not None:
            self._item(frame)

    async def request(self, data, want, timeout_ms=ANSWER_MS, item=None):
        """Sends a command and returns the first answer whose code is in `want`. item(frame) gets all others."""
        async with self._lock:
            await self._send(data)
            self._answer, self._item, self._want = None, item, want
            self._last = ticks_ms()
            try:
                while self._answer is None:
                    if self.sock is None:
                        raise LinkError("connection lost")
                    if ticks_diff(ticks_ms(), self._last) > timeout_ms:
                        raise Timeout("no answer from the node")
                    await hal.sleep_ms(10)
                return self._answer
            finally:
                self._want = self._item = None

    async def _send(self, data):
        buf = P.frame(data)
        deadline = ticks_add(ticks_ms(), ANSWER_MS)
        while buf:
            if self.sock is None:
                raise LinkError("connection lost")
            try:
                n = self.sock.send(buf) or 0
            except OSError as e:
                if e.args[0] not in httpc._EAGAIN:
                    self.close()
                    raise LinkError("connection lost")
                n = 0
            buf = buf[n:]
            if buf:
                if ticks_diff(deadline, ticks_ms()) <= 0:
                    raise Timeout("no answer from the node")
                await hal.sleep_ms(10)

    async def push_out(self, data):
        """Command without an answer (restart)."""
        async with self._lock:
            await self._send(data)
