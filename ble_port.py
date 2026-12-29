"""
Bluetooth of the Tab5: search for MeshCore nodes, and the connection to one of them (mesh_link.BleLink). The node has the
companion firmware with Bluetooth, the one the phone app uses. One notification or one write carries one frame.

Pairing uses the PIN of the node, "LE legacy" with an encrypted and authenticated connection. "Secure connections" ended in the last
step of the pairing with a Heltec V4 (MeshCore), the reason is not known. The keys are only kept in the memory: after a restart of the
Tab5 it pairs again with the stored PIN.

The Tab5 has no Bluetooth of its own, its WiFi chip (ESP32-C6) does it. That chip needs firmware 2.5.2 or later, and the Tab5
tab5-firmware bms7 or later (the request for the PIN, switching off without a crash).
"""

import asyncio

import hal
from hal import ticks_add, ticks_diff, ticks_ms

try:
    import bluetooth
except ImportError:
    bluetooth = None

MIN_FIRMWARE = 7
SCAN_MS = 5000
CONNECT_MS = 8000
PAIR_MS = 20000
STEP_MS = 5000
MAX_FRAME = 172                 # of MeshCore; a packet needs 3 bytes more
MTU = 185
MAX_SEEN = 100                  # devices remembered during a search

SCAN_RESULT, SCAN_DONE, CONNECTED, DISCONNECTED, SERVICE, SERVICES_DONE, CHAR, CHARS_DONE = 5, 6, 7, 8, 9, 10, 11, 12
WRITTEN, NOTIFY, MTU_SET, ENCRYPTED, GET_SECRET, SET_SECRET, PASSKEY = 17, 18, 21, 28, 29, 30, 31
PIN_INPUT = 2                   # passkey action: the PIN is shown by the other side
KEYBOARD_ONLY = 2               # what the Tab5 can do for the pairing
NO_CONN = 0xFFFF
_UART = "6e40000{}-b5a3-f393-e0a9-e50e24dcca9e"         # service 1, to the node 2, from the node 3
_UART_RAW = bytes((0x9E, 0xCA, 0xDC, 0x24, 0x0E, 0xE5, 0xA9, 0xE0, 0x93, 0xF3, 0xA3, 0xB5, 0x01, 0x00, 0x40, 0x6E))

LOCK = asyncio.Lock()           # one search or one connection attempt at a time
_S = {"ble": None, "node": None, "seen": None, "done": False, "broken": False, "wanted": False}


class BleError(Exception):
    pass


def firmware_ok(name):
    """'M5STACK Tab5 BMS7 with ESP32P4' -> True"""
    n = name.upper().find("BMS")
    digits = ""
    while n >= 0 and n + 3 + len(digits) < len(name) and name[n + 3 + len(digits)].isdigit():
        digits += name[n + 3 + len(digits)]
    return bool(digits) and int(digits) >= MIN_FIRMWARE


def supported():
    return hasattr(bluetooth, "BLE") and firmware_ok(hal.firmware_name())


def state():
    """For the symbol in the status bar: 'on' (connected to the node), 'wait' (connects or searches) or 'off'."""
    n = _S["node"]
    if n is not None and n.secure and not n.lost:
        return "on"
    return "wait" if _S["wanted"] or _S["ble"] is not None else "off"


# ---------------------------------------------------------------------
# Events of the Bluetooth stack: only remember them, everything else happens in the loop
# ---------------------------------------------------------------------
def _advert(data):
    """-> (name, has the UART service)"""
    name, uart, i = b"", False, 0
    while i + 1 < len(data) and data[i]:
        kind, value = data[i + 1], data[i + 2:i + 1 + data[i]]
        if kind in (8, 9):
            name = value
        elif kind in (6, 7):
            uart = uart or any([value[k:k + 16] == _UART_RAW for k in range(0, len(value), 16)])
        i += 1 + data[i]
    return name, uart


def _irq(event, d):
    if event == SCAN_RESULT:
        seen = _S["seen"]
        if seen is None:
            return
        key = d[0], bytes(d[1])
        if key not in seen and len(seen) >= MAX_SEEN:
            return
        name, uart = _advert(bytes(d[4]))
        old = seen.get(key) or (b"", False, -999)               # the name often comes in a packet of its own
        seen[key] = name or old[0], uart or old[1], max(d[3], old[2])
    elif event == SCAN_DONE:
        _S["done"] = True
    elif event == GET_SECRET:
        return None                                             # nothing stored: the stack keeps its keys in the memory
    elif event == SET_SECRET:
        return True
    elif _S["node"] is not None:
        _S["node"].event(event, d)


class Node:
    """Connection to one node."""

    def __init__(self, ble):
        self.ble = ble
        self.conn = None
        self.lost = False
        self.ask = None                 # kind of PIN the stack wants
        self.secure = None
        self.mtu = 0
        self.range = None               # handles of the service
        self.rx = self.tx = None        # to the node, from the node
        self.done = 0                   # last event that ended a step
        self.writing = False
        self.frames = []

    def event(self, e, d):
        if e == CONNECTED:
            self.conn = d[0]
        elif e == DISCONNECTED:
            if d[0] == self.conn or (self.conn is None and d[0] == NO_CONN):
                self.lost = True
        elif d[0] != self.conn:
            return                      # still from the connection before
        elif e == NOTIFY:
            if d[1] == self.tx:
                self.frames.append(bytes(d[2]))
        elif e == WRITTEN:
            self.writing = False
            if d[2]:
                self.lost = True
        elif e == PASSKEY:
            self.ask = d[1]
        elif e == ENCRYPTED:
            self.secure = bool(d[1] and d[2])
        elif e == MTU_SET:
            self.mtu = d[1]
        elif e == SERVICE:
            self.range = d[1], d[2]
        elif e == CHAR:
            u = bluetooth.UUID(d[4])
            if u == bluetooth.UUID(_UART.format(2)):
                self.rx = d[2]
            elif u == bluetooth.UUID(_UART.format(3)):
                self.tx = d[2]
        elif e in (SERVICES_DONE, CHARS_DONE):
            self.done = e

    async def wait(self, check, ms, text="no answer from the node"):
        end = ticks_add(ticks_ms(), ms)
        while not check():
            if self.lost:
                raise BleError("the node has ended the connection" if self.conn is not None else "node not found, is it in reach and free?")
            if ticks_diff(end, ticks_ms()) <= 0:
                raise BleError(text)
            await hal.sleep_ms(10)

    async def open(self, kind, addr, pin):
        b = self.ble
        b.gap_connect(kind, addr, CONNECT_MS)
        await self.wait(lambda: self.conn is not None, CONNECT_MS + 1000, "node not found, is it in reach and free?")
        b.gap_pair(self.conn)
        await self.wait(lambda: self.ask is not None or self.secure is not None, PAIR_MS)
        if self.secure is None:
            if self.ask != PIN_INPUT:
                raise BleError("the node wants another kind of pairing")
            b.gap_passkey(self.conn, PIN_INPUT, int(pin))
            await self.wait(lambda: self.secure is not None, PAIR_MS)
        if not self.secure:
            raise BleError("pairing failed, is the PIN right?")
        b.gattc_exchange_mtu(self.conn)
        await self.wait(lambda: self.mtu, STEP_MS)
        if self.mtu < MAX_FRAME + 3:
            raise BleError("the packets of the node are too small")
        b.gattc_discover_services(self.conn, bluetooth.UUID(_UART.format(1)))
        await self.wait(lambda: self.done == SERVICES_DONE, STEP_MS)
        if self.range:
            b.gattc_discover_characteristics(self.conn, self.range[0], self.range[1])
            await self.wait(lambda: self.done == CHARS_DONE, STEP_MS)
        if self.rx is None or self.tx is None:
            raise BleError("the Bluetooth device is not a node")
        self.writing = True                                     # switch the notifications on; the switch follows the value
        b.gattc_write(self.conn, self.tx + 1, b"\x01\x00", 1)
        await self.wait(lambda: not self.writing, STEP_MS)

    def read(self):
        """-> frame, None if there is nothing, b"" at the end of the connection"""
        if self.frames:
            return self.frames.pop(0)
        return b"" if self.lost else None

    async def write(self, data):
        """Hands one frame over. Returns without waiting for its confirmation: the answer may be there before it."""
        await self.wait(lambda: not self.writing, STEP_MS)
        if self.lost:
            raise BleError("connection lost")
        self.writing = True
        try:
            self.ble.gattc_write(self.conn, self.rx, data, 1)
        except OSError as e:
            self.writing = False
            raise BleError("Bluetooth: {}".format(e))

    def close(self):
        try:
            if self.conn is None:
                self.ble.gap_connect(None)                      # still searching for it
            elif not self.lost:
                self.ble.gap_disconnect(self.conn)
        except OSError:
            pass


# ---------------------------------------------------------------------
def _on():
    if not supported():
        raise BleError("Bluetooth needs the Tab5 firmware bms7 or later")
    if _S["broken"]:                                            # every try would stop everything for 5 s
        raise BleError("the radio chip of the Tab5 needs an update for Bluetooth")
    if _S["ble"] is None:
        b = bluetooth.BLE()
        try:
            b.active(True)
        except OSError as e:
            _S["broken"] = True
            print("Bluetooth:", repr(e))
            raise BleError("the radio chip of the Tab5 needs an update for Bluetooth")
        b.irq(_irq)
        b.config(mitm=True, bond=True, le_secure=False, io=KEYBOARD_ONLY, mtu=MTU)
        _S["ble"] = b
    return _S["ble"]


def _off():
    """Switches Bluetooth off; the stack forgets its keys."""
    b, _S["ble"], _S["node"] = _S["ble"], None, None
    if b is not None:
        try:
            b.active(False)
        except OSError as e:
            print("Bluetooth:", repr(e))


hal.BEFORE_RESET.append(_off)           # a restart with an open connection made the Tab5 crash (seen once)


async def connect(kind, addr, pin):
    """kind: 0 public, 1 random address; addr: "AA:BB:CC:DD:EE:FF" -> Node; BleError"""
    _S["wanted"] = True
    async with LOCK:
        b = _on()
        old = _S["node"]
        if old is not None and old.conn is not None and not old.lost:
            old.close()
            end = ticks_add(ticks_ms(), 2000)
            while not old.lost and ticks_diff(end, ticks_ms()) > 0:
                await hal.sleep_ms(10)
        n = _S["node"] = Node(b)
        ok = False
        try:
            await n.open(kind, bytes([int(x, 16) for x in addr.split(":")]), pin)
            ok = True
        except OSError as e:
            raise BleError("Bluetooth: {}".format(e))
        finally:
            if not ok:
                n.close()
                if n.secure is False:                           # wrong PIN, or the node has forgotten the keys: start afresh
                    _off()
        return n


def release():
    """The node is not connected over Bluetooth (any more)."""
    _S["wanted"] = False
    if _S["ble"] is not None and not LOCK.locked():             # otherwise the search switches it off
        _off()


async def scan(ms=SCAN_MS):
    """-> [{"addr", "type", "name", "rssi"}], the strongest first. A node that is connected cannot be found."""
    async with LOCK:
        b = _on()
        try:
            _S.update(seen={}, done=False)
            b.gap_scan(ms, 60000, 40000, True)
            end = ticks_add(ticks_ms(), ms + 1500)
            while not _S["done"] and ticks_diff(end, ticks_ms()) > 0:
                await hal.sleep_ms(20)
            if not _S["done"]:
                b.gap_scan(None)
            seen = _S["seen"]
        except OSError as e:
            raise BleError("Bluetooth: {}".format(e))
        finally:
            _S["seen"] = None
            if not _S["wanted"]:
                _off()
    out = [{"addr": ":".join(["{:02X}".format(x) for x in k[1]]), "type": k[0], "name": v[0], "rssi": v[2]} for k, v in seen.items() if v[1]]
    out.sort(key=lambda n: -n["rssi"])
    return out
