"""
Module "bluetooth" of the firmware for tests on the PC: a node in reach, connected to the simulated node over TCP. Frames travel without
their header, one per notification or write, as in the real one. Events come from the loop, a little later.
"""
import asyncio
import socket

import ble_port as B
import mesh_proto as P


class UUID:
    def __init__(self, u):
        self.u = u.u if isinstance(u, UUID) else u

    def __eq__(self, other):
        return self.u == other.u


class Air:
    """Stands in for the module; .BLE() gives the one radio."""
    UUID = UUID

    def __init__(self, port, pin="246813", name=b"MeshCore-Test"):
        self.port, self.pin, self.name = port, pin, name
        self.addr = bytes((1, 2, 3, 4, 5, 6))
        self.reach, self.refuse_on = True, False
        self.keys = False               # paired, until Bluetooth is switched off
        self.asked = 0                  # how often a PIN was needed
        self.on = False
        self.log = []
        self.sock, self.handle, self.irq_f = None, 64, None
        self.parser = None

    def BLE(self):
        return self

    def active(self, on=None):
        if on is None:
            return self.on
        if on and self.refuse_on:
            raise OSError(5)
        self.log.append("on" if on else "off")
        self.on = on
        if not on:
            self.keys = False
            self._drop()

    def irq(self, f):
        self.irq_f = f

    def config(self, **kw):
        assert kw["mitm"] and kw["bond"] and not kw["le_secure"]

    def _later(self, *event):
        asyncio.get_running_loop().call_later(0.005, lambda: self.on and self.irq_f(*event))

    def gap_scan(self, ms, *_a):
        if ms is None:
            return
        uart = bytes((17, 7)) + B._UART_RAW
        self._later(5, (0, b"\x11" * 6, 0, -40, b"\x05\x09Uhr1"))
        self._later(5, (0, b"\x12" * 6, 0, -40, b"\x30\x09"))               # damaged
        if self.reach and self.sock is None:
            self._later(5, (0, memoryview(self.addr), 0, -60, memoryview(b"\x02\x01\x06" + uart)))
            self._later(5, (0, memoryview(self.addr), 4, -58, memoryview(bytes((len(self.name) + 1, 9)) + self.name)))
        self._later(6, None)

    def gap_connect(self, kind, addr=None, ms=0):
        if kind is None:
            return
        if not self.reach or addr != self.addr:
            return self._later(8, (0xFFFF, 0xFF, b""))
        self.handle += 1
        self.sock = socket.create_connection(("127.0.0.1", self.port))
        self.sock.setblocking(False)
        self.parser = P.Parser()
        self.secure = self.notify = False
        asyncio.get_running_loop().add_reader(self.sock, self._data)
        self._later(7, (self.handle, 0, addr))

    def gap_disconnect(self, conn):
        self._drop()

    def _drop(self):
        if self.sock is not None:
            asyncio.get_running_loop().remove_reader(self.sock)
            self.sock.close()
            self.sock = None
            self._later(8, (self.handle, 0, self.addr))

    def lose(self):
        """The node goes out of reach."""
        self.reach = False
        self._drop()

    def gap_pair(self, conn):
        if self.keys:
            self.secure = True
            return self._later(28, (conn, 1, 1, 1, 16))
        self.asked += 1
        self._later(31, (conn, 2, 0))

    def gap_passkey(self, conn, action, pin):
        self.secure = self.keys = action == 2 and pin == int(self.pin)
        self._later(28, (conn, int(self.secure), int(self.secure), int(self.secure), 16))
        if not self.secure:
            asyncio.get_running_loop().call_later(0.03, self._drop)

    def gattc_exchange_mtu(self, conn):
        self._later(21, (conn, 176))

    def gattc_discover_services(self, conn, uuid):
        self._later(9, (conn, 40, 45, uuid))
        self._later(10, (conn, 0))

    def gattc_discover_characteristics(self, conn, a, b):
        assert (a, b) == (40, 45)
        self._later(11, (conn, 41, 42, 18, UUID(B._UART.format(3))))
        self._later(11, (conn, 44, 45, 8, UUID(B._UART.format(2))))
        self._later(12, (conn, 0))

    def gattc_write(self, conn, handle, data, mode):
        assert self.secure and mode == 1 and len(data) <= 172 and conn == self.handle
        if handle == 43:
            self.notify = data == b"\x01\x00"
        else:
            assert handle == 45 and self.notify
            self.sock.send(P.frame(bytes(data)))
        self._later(17, (conn, handle, 0))

    def _data(self):
        try:
            data = self.sock.recv(4096)
        except OSError:
            data = b""
        if not data:
            return self._drop()
        for f in self.parser.feed(data):
            self.irq_f(18, (self.handle, 42, memoryview(f)))        # may come before the confirmation of the write
