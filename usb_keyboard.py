"""
USB keyboard at the USB-A socket of the Tab5 (module "usbhost" of the firmware, boot protocol, no hubs).

task() asks the driver every POLL_MS and puts the keys into KEYS: one character, or a name from NAMES. The display task
takes them from there (screens.key). The driver only reports which keys are down; layout, Caps Lock, dead keys and
repetition are done here. Nothing happens if the firmware has no USB host (PC, other devices).
"""

import asyncio

import hal
import usb_port
from usb_port import usbhost

POLL_MS = 15
DELAY_MS, REPEAT_MS = 450, 45       # a key held down
MAX_KEYS = 64
START_MS = 3000                     # not during the start: network and web interface first
KEYS = []
STATE = {"device": "", "text": "not connected" if usbhost else "not supported"}

NAMES = {0x28: "ENTER", 0x58: "ENTER", 0x29: "ESC", 0x2A: "BACKSPACE", 0x2B: "TAB", 0x4C: "BACKSPACE", 0x4A: "HOME", 0x4B: "PGUP",
         0x4D: "END", 0x4E: "PGDN", 0x51: "DOWN", 0x52: "UP", 0x50: "LEFT", 0x4F: "RIGHT"}
NAMES.update({0x3A + i: "F{}".format(i + 1) for i in range(12)})
ONCE = ("ENTER", "ESC", "TAB")      # never repeated
CAPS = 0x39
SHIFT, CTRL, ALT, ALTGR, GUI = 0x22, 0x11, 0x04, 0x40, 0x88

# Usage 0x1E-0x27 = row of digits, 0x2D-0x38 and 0x64 = signs; plain, with shift, with AltGr
_DIGITS = "1234567890"
_LAYOUT = {
    "de": ({0x2D: "ß", 0x2E: "´", 0x2F: "ü", 0x30: "+", 0x31: "#", 0x32: "#", 0x33: "ö", 0x34: "ä", 0x35: "^", 0x36: ",", 0x37: ".", 0x38: "-", 0x64: "<"},
           {0x2D: "?", 0x2E: "`", 0x2F: "Ü", 0x30: "*", 0x31: "'", 0x32: "'", 0x33: "Ö", 0x34: "Ä", 0x35: "°", 0x36: ";", 0x37: ":", 0x38: "_", 0x64: ">"},
           "!\"§$%&/()=",
           {0x14: "@", 0x08: "€", 0x10: "µ", 0x1F: "²", 0x20: "³", 0x24: "{", 0x25: "[", 0x26: "]", 0x27: "}", 0x2D: "\\", 0x30: "~", 0x64: "|"}),
    "us": ({0x2D: "-", 0x2E: "=", 0x2F: "[", 0x30: "]", 0x31: "\\", 0x32: "\\", 0x33: ";", 0x34: "'", 0x35: "`", 0x36: ",", 0x37: ".", 0x38: "/", 0x64: "\\"},
           {0x2D: "_", 0x2E: "+", 0x2F: "{", 0x30: "}", 0x31: "|", 0x32: "|", 0x33: ":", 0x34: "\"", 0x35: "~", 0x36: "<", 0x37: ">", 0x38: "?", 0x64: "|"},
           "!@#$%^&*()", {}),
}
_UMLAUT = {"ä": "Ä", "ö": "Ö", "ü": "Ü"}
_DEAD = {"´": ("aeiouAEIOU", "áéíóúÁÉÍÓÚ"), "`": ("aeiouAEIOU", "àèìòùÀÈÌÒÙ"), "^": ("aeiouAEIOU", "âêîôûÂÊÎÔÛ")}
_PAD = "/*-+"


def char(code, mods, layout, caps=False):
    """Character of a key, "" = none. The Alt key on the left is no AltGr."""
    shift = bool(mods & SHIFT)
    plain, shifted, digits, altgr = _LAYOUT.get(layout) or _LAYOUT["de"]
    if mods & ALTGR and altgr:
        return altgr.get(code, "")
    if mods & (CTRL | ALT | GUI):
        return ""
    if 0x04 <= code <= 0x1D:
        c = "abcdefghijklmnopqrstuvwxyz"[code - 4]
        if layout != "us":
            c = {"y": "z", "z": "y"}.get(c, c)
        return c.upper() if shift != caps else c
    if 0x1E <= code <= 0x27:
        return (digits if shift else _DIGITS)[code - 0x1E]
    if code == 0x2C:
        return " "
    if 0x54 <= code <= 0x57:
        return _PAD[code - 0x54]
    if 0x59 <= code <= 0x62:
        return _DIGITS[code - 0x59]
    if code == 0x63:
        return "." if layout == "us" else ","
    if caps and plain.get(code) in _UMLAUT:
        shift = not shift
    return (shifted if shift else plain).get(code, "")


class Decoder:
    """Turns the reports of the driver (modifiers, keys that are down) into keys."""

    def __init__(self):
        self.layout = "de"
        self.caps = False
        self.release()

    def release(self):
        self.down = ()
        self.dead = ""
        self.held = None            # (usage code, keys to repeat, time of the next one)

    def _translate(self, code, mods):
        name = NAMES.get(code)
        if name:
            self.dead = ""
            return ["WORD" if name == "BACKSPACE" and mods & CTRL else name]
        c = char(code, mods, self.layout, self.caps)
        if not c:
            return []
        if self.dead:
            d, self.dead = self.dead, ""
            if c == " " or c == d:
                return [d]
            a, b = _DEAD[d]
            return [b[a.index(c)]] if c in a else [d, c]
        if self.layout != "us" and c in _DEAD:
            self.dead = c
            return []
        return [c]

    def report(self, mods, keys, now):
        """-> list of new keys"""
        out = []
        for code in keys:
            if code in self.down:
                continue
            if code == CAPS:
                self.caps = not self.caps
                continue
            new = self._translate(code, mods)
            out += new
            self.held = (code, new, hal.ticks_add(now, DELAY_MS)) if new and new[0] not in ONCE else None
        self.down = tuple(keys)
        if self.held and self.held[0] not in keys:
            self.held = None
        return out

    def repeat(self, now):
        if not self.held or hal.ticks_diff(now, self.held[2]) < 0:
            return []
        self.held = (self.held[0], self.held[1], hal.ticks_add(now, REPEAT_MS))
        return self.held[1]


DECODER = Decoder()


def event(e, now):
    """One event of the driver (dict of usbhost.HIDHost.read)."""
    kind = e.get("event")
    if e.get("protocol") != "keyboard":
        if kind == "unsupported" and not STATE["device"]:
            STATE["text"] = "device not supported"
        return
    if kind == "connected":
        STATE.update(device="{:04x}:{:04x}".format(e.get("vid", 0), e.get("pid", 0)), text="connected")
        DECODER.release()
        print("USB keyboard:", STATE["device"])
    elif kind == "disconnected":
        STATE.update(device="", text="not connected")
        DECODER.release()
        print("USB keyboard: disconnected")
    elif kind == "input":
        if not e.get("rollover"):                   # too many keys at once: the report says nothing
            put(DECODER.report(e["modifiers"], e["keys"], now))
    elif kind in ("error", "unsupported"):
        DECODER.release()                           # the release of a key may be lost: do not repeat it for ever
        if not STATE["device"]:
            STATE["text"] = "not supported ({})".format(e.get("error", "-"))
        print("USB keyboard:", kind, e.get("error"))


def put(keys):
    for k in keys:
        if len(KEYS) < MAX_KEYS:
            KEYS.append(k)


async def task():
    if usbhost is None:
        return
    await hal.sleep_ms(START_MS)
    wait = 5
    while True:
        if usb_port.NODE[0]:
            STATE.update(device="", text="off, the node uses the socket")
            await hal.sleep_ms(500)
            continue
        host = None
        try:
            host = usbhost.HIDHost()
            STATE["text"] = "not connected"
            dropped = 0
            while not usb_port.NODE[0]:
                now = hal.ticks_ms()
                e = host.read()
                while e is not None:
                    wait = 5
                    event(e, now)
                    e = host.read()
                if host.dropped() != dropped:
                    dropped = host.dropped()
                    DECODER.release()
                # the release of the key may be waiting while the loop was busy: only repeat after reading
                put(DECODER.repeat(now) if len(KEYS) < 4 else ())
                await hal.sleep_ms(POLL_MS)
        except Exception as e:
            print("USB keyboard:", repr(e))
            STATE.update(device="", text="error")
            DECODER.release()
        try:
            if host is not None:
                host.deinit()
        except Exception as e:
            print("USB keyboard:", repr(e))
        if usb_port.NODE[0]:
            DECODER.release()
            wait = 5
            continue
        await hal.sleep_ms(wait * 1000)
        wait = min(300, wait * 4)
