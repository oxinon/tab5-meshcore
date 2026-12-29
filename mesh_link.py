"""
Connection to the MeshCore node over the network (Link), at the USB-A socket (UsbLink) or over Bluetooth (BleLink): sends one command at a time and
hands over what the node reports by itself. Never blocks: the connection is polled, everything else runs in between.
"""

import asyncio
import select
import socket

import ble_port
import hal
import httpc
import mesh_proto as P
import ntp_clock
import usb_port
from hal import ticks_add, ticks_diff, ticks_ms

CONNECT_MS = 10000
ANSWER_MS = 5000
USB_WAIT_MS = 4000               # for the keyboard to let go of the socket, and for a device


class LinkError(Exception):
    pass


class Timeout(LinkError):
    pass


class Link:
    lan = True

    def __init__(self, on_push):
        """on_push(frame): notifications (first byte from 0x80) and received messages"""
        self.on_push = on_push
        self.sock = None
        self._poller = None
        self.closed_by_node = False
        self.heard = False              # has the node sent anything?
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
        self._poller = select.poll()
        self._poller.register(s, select.POLLIN)
        self.sock = s

    def _read(self):
        """-> data, None if there is nothing, b"" at the end of the connection"""
        for item in self._poller.poll(0):
            if item[1] & (select.POLLIN | httpc._POLLERR | httpc._POLLHUP):
                try:
                    return self.sock.recv(1024)
                except OSError as e:
                    if e.args[0] not in httpc._EAGAIN:
                        return b""
        return None

    def _write(self, buf):
        """-> number of bytes taken; OSError if the connection is gone"""
        try:
            return self.sock.send(buf) or 0
        except OSError as e:
            if e.args[0] not in httpc._EAGAIN:
                raise
        return 0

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
        while self.sock is s:
            data = self._read()
            if data is None:
                await hal.sleep_ms(15)
                continue
            if not data:
                if self.sock is s:
                    self.closed_by_node = self.lan          # with USB and Bluetooth nobody else can have taken the node
                    self.close()
                return
            for frame in parser.feed(data):
                self._dispatch(frame)
            await hal.sleep_ms(2)

    def _dispatch(self, frame):
        code = frame[0]
        self.heard = True
        if self.lan:
            httpc.LAST_OK[0] = ticks_ms()                   # sign of life for lan_guard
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
                n = self._write(buf)
            except OSError:
                self.close()
                raise LinkError("connection lost")
            buf = buf[n:]
            if buf:
                if ticks_diff(deadline, ticks_ms()) <= 0:
                    raise Timeout("no answer from the node")
                await hal.sleep_ms(10)

    async def push_out(self, data):
        """Command without an answer (restart)."""
        async with self._lock:
            await self._send(data)


class UsbLink(Link):
    """Node with the companion firmware for USB at the USB-A socket: the same frames as over TCP."""
    lan = False

    async def open(self, host="", port=0, timeout_ms=USB_WAIT_MS):
        if not usb_port.supported():
            raise LinkError("the Tab5 needs firmware bms6 or later for a node at the USB socket")
        deadline = ticks_add(ticks_ms(), timeout_ms)
        try:
            while True:
                try:
                    s = usb_port.open_serial()
                    break
                except OSError as e:
                    if ticks_diff(deadline, ticks_ms()) <= 0:
                        raise LinkError("USB socket: {}".format(e))
                await hal.sleep_ms(50)
            deadline = ticks_add(ticks_ms(), timeout_ms)
            while not s.session():
                if ticks_diff(deadline, ticks_ms()) <= 0:
                    i = s.info()
                    if i["vid"] and not i["supported"]:
                        raise LinkError("the USB device is not a node")
                    raise LinkError("USB error {}".format(i["error"]) if i["vid"] else "nothing found at the USB socket")
                await hal.sleep_ms(50)
            while s.read(4096):                 # leftovers of an earlier connection, messages of the start
                pass
            self._session = s.session()
        except OSError as e:                    # the driver has given up
            usb_port.release()
            raise LinkError("USB socket: {}".format(e))
        self.sock = s

    def _read(self):
        try:
            data = self.sock.read(1024)
            return data or (None if self.sock.session() == self._session else b"")
        except OSError:
            return b""

    def _write(self, buf):
        if self.sock.session() != self._session:
            raise OSError("unplugged")
        return self.sock.write(buf)

    def close(self):
        self.sock = None                        # the socket itself stays open, see usb_port.py


class BleLink(Link):
    """Node with Bluetooth. A frame has no header there: _read() adds the one the parser expects."""
    lan = False

    async def open(self, host, target, timeout_ms=0):
        """target: (kind of address, address, PIN)"""
        try:
            self.sock = await ble_port.connect(*target)
        except ble_port.BleError as e:
            raise LinkError(str(e))

    def _read(self):
        d = self.sock.read()
        return P.node_frame(d) if d else d

    async def _send(self, data):
        if self.sock is None:
            raise LinkError("connection lost")
        try:
            await self.sock.write(data)
        except ble_port.BleError:
            self.close()
            raise LinkError("connection lost")
