"""
Hardware layer for the M5Stack Tab5 (ESP32-P4): everything that differs between the device and a PC.

Tab5 (ESP32-P4 rev. v1.3, 16 MB flash, 32 MB PSRAM, 5 inch display 1280x720, touch GT911):
  Display   landscape = M5.Lcd.setRotation(3), 1 = turned by 180 degrees; upright 0 (posture.py).
  LAN       M5Stack LAN Module PoE (W5500) at the back on the M5-Bus: SPI MOSI G18 / MISO G19 / SCK G5,
            CS G52 (bus 10), RST G48 (bus 22), INT G51 (bus 26). Checked on the device:
            DHCP address after ~10 s.
  RS485     built in (SIT3088, 120 ohm termination switchable): RX G21, TX G20, DIR G34
            (according to the M5Stack documentation, not used here)
  Port A    HY2.0-4P: G53 / G54
  Buttons   none (only reset/power) -> operated by touch (navigation bar at the bottom)

Firmware: tab5-firmware (56 sockets, ROMFS) or the original UIFlow2 (10 sockets).
On the PC (tests, pc/run_pc.py) the same modules run under CPython.
"""

import gc as _gc
import sys
import time as _time

try:
    import uasyncio as asyncio      # MicroPython
except ImportError:                 # CPython
    import asyncio
try:
    import uselect as _select       # MicroPython
except ImportError:                 # CPython
    import select as _select

IS_MICROPYTHON = sys.implementation.name == "micropython"
IS_DEVICE = sys.platform == "esp32"
BOARD = "Tab5"


def firmware_name():
    """Board name of the firmware, e.g. 'M5STACK Tab5 BMS5 with ESP32P4' (on the PC 'PC')."""
    return str(getattr(sys.implementation, "_machine", "")) if IS_DEVICE else "PC"


IS_BMS_FW = "bms" in firmware_name().lower()
# Free sockets for own services besides HTTP/HTTPS: the original UIFlow2 has only 10 lwIP sockets
# (measured), our firmware 56. PC: no limit.
SOCKETS_FREE = (40 if IS_BMS_FW else 2) if IS_DEVICE else 32

PORT_A = {"sda": 53, "scl": 54}
RS485 = {"tx": 20, "rx": 21, "dir": 34}
LAN_PINS = {"cs": 52, "rst": 48, "int": 51}       # LAN Module PoE (W5500) on the M5-Bus of the Tab5
LAN_INT_FALLBACK = 51
LAN_SPI = {"id": 1, "sck": 5, "mosi": 18, "miso": 19}   # SPI of the M5-Bus (as module.mbus of the firmware)
HAS_BUTTONS = False
ROTATION_LANDSCAPE = 3
ROTATION_PORTRAIT = 0       # the side that is on the right in landscape is at the top
# Acceleration sensor BMI270 (M5.Imu): (axis, sign) that points to the right and to the top of the picture in landscape
ACCEL_RIGHT, ACCEL_UP = (1, 1), (0, 1)        # measured on the device

if hasattr(_time, "ticks_ms"):
    ticks_ms = _time.ticks_ms
    ticks_diff = _time.ticks_diff
    ticks_add = _time.ticks_add
    ticks_us = _time.ticks_us
else:  # CPython (PC)
    def ticks_ms():
        return int(_time.monotonic() * 1000)

    def ticks_us():
        return _time.monotonic_ns() // 1000

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b


_sleep_ms = getattr(asyncio, "sleep_ms", None)


def sleep_ms(ms):
    """Awaitable: asyncio.sleep_ms (MicroPython) or asyncio.sleep (CPython). No async def, because
    sleep_ms of MicroPython returns a reused generator (no memory), while the async wrapper
    allocated 48 B per call. Use only with await."""
    if _sleep_ms is not None:
        return _sleep_ms(int(ms))
    return asyncio.sleep(ms / 1000.0)


def poller(sock):
    """Ask whether a socket can be read (for readable()). An empty recvfrom on a
    non-blocking socket raises OSError in MicroPython and allocates ~1.5 KB of heap."""
    p = _select.poll()
    p.register(sock, _select.POLLIN)
    return p


def readable(p):
    """True if a datagram is waiting. MicroPython: ipoll(0) allocates no memory."""
    if hasattr(p, "ipoll"):
        for _ in p.ipoll(0):
            return True
        return False
    return bool(p.poll(0))


def pause():
    """Awaitable: hand over to other tasks for a moment (without memory, see sleep_ms)."""
    return sleep_ms(0)


def auto_rotation():
    """Rotation for M5.Lcd.setRotation: Tab5 landscape = 3 (panel 720x1280 portrait)."""
    return ROTATION_LANDSCAPE, "Tab5"


def accel():
    """-> (right, up, total) in g: what a resting device measures against gravity, seen in landscape."""
    import M5
    a = M5.Imu.getAccel()
    return (a[ACCEL_RIGHT[0]] * ACCEL_RIGHT[1], a[ACCEL_UP[0]] * ACCEL_UP[1],
            (a[0] * a[0] + a[1] * a[1] + a[2] * a[2]) ** 0.5)


BEFORE_RESET = []               # f() of drivers that have to be switched off before a restart


def before_reset():
    for f in BEFORE_RESET:
        try:
            f()
        except Exception as e:
            print("before the restart:", repr(e))


def reset():
    """Restart the device (on the PC: end the program)."""
    before_reset()
    if IS_DEVICE:
        import machine
        machine.reset()
    raise SystemExit(0)


_hostname = None


def hostname():
    """Id of the device: tab5-<last 3 bytes of the chip id>."""
    global _hostname
    if _hostname is None:
        import app_info
        name = app_info.SLUG
        if IS_DEVICE:
            try:
                import machine
                import binascii
                name = "tab5-" + binascii.hexlify(machine.unique_id()[-3:]).decode()
            except Exception:
                pass
        else:
            try:
                import socket
                name = socket.gethostname()
            except Exception:
                pass
        _hostname = name
    return _hostname


_MEM = [None, None]       # [value, time ms]


def mem_free(max_age_ms=10000):
    """Free heap, measured at most every 10 s (gc.mem_free() walks through the heap)."""
    try:
        now = ticks_ms()
        if _MEM[0] is None or abs(ticks_diff(now, _MEM[1])) >= max_age_ms:
            _MEM[0], _MEM[1] = _gc.mem_free(), now
        return _MEM[0]
    except Exception:
        return None


def battery():
    """(percent, volt) of the battery or (None, None)."""
    if not IS_DEVICE:
        return None, None
    try:
        import M5
        lvl = M5.Power.getBatteryLevel()
        mv = M5.Power.getBatteryVoltage()
        return (int(lvl) if lvl is not None and lvl >= 0 else None), (mv / 1000.0 if mv else None)
    except Exception:
        return None, None


def charging():
    """True while the battery is charged (for the flash in the battery symbol). On the PC False."""
    if not IS_DEVICE:
        return False
    try:
        import M5
        return bool(M5.Power.isCharging())
    except Exception:
        return False


# Sound: only M5.Speaker.tone() -- never end()/begin() and no access to the codec ES8388 or the amplifier (I/O expander
# 0x43) over I2C. Found on the device by listening: the first tone() after the start can be heard;
# once the codec was written again (end()+begin(), M5Unified values with a running clock) or read/written with
# machine.I2C(1, scl=32, sda=31), the speaker stays silent -- although all
# registers (expander 0x76 = SPK_EN on, codec power/DAC/mute/level) read back correctly.
# isPlaying() only reports the running I2S output, not whether anything can be heard; so only counters, no action.
# Result in BEEP (last_t is set by the application with its clock).
BEEP_VOLUME = 128
VOLUME = [None]          # chosen volume 0-255 (levels.py), None = as the firmware has set it
BEEP = {"n": 0, "ok": 0, "fail": 0, "silent": 0, "not_running": 0, "last_t": 0, "last_ms": 0, "last": "",
        "volume": None}


# Test button: three tones of different length -- which one can be heard? (Assumption: the clock to the codec
# only runs during a tone and the codec starts "click-free" -> short tones get lost completely or in part)
TEST_TONES = ((2000, 150), (2000, 400), (2000, 1000))


async def beep_series(tones=TEST_TONES, gap_ms=1500):
    for f, ms in tones:
        beep(f, ms)
        await sleep_ms(ms + gap_ms)


def volume():
    """Volume of the next tone, 0-255."""
    if VOLUME[0] is not None:
        return VOLUME[0]
    if not IS_DEVICE:
        return BEEP_VOLUME
    try:
        import M5
        return M5.Speaker.getVolume() or BEEP_VOLUME
    except Exception:
        return BEEP_VOLUME


def beep(freq=2200, ms=180):
    """Short tone from the speaker (M5Unified plays in the background). -> True if it plays. Nothing on the PC."""
    if VOLUME[0] == 0:
        return False
    BEEP["n"] += 1
    if not IS_DEVICE:
        BEEP["last"] = "pc"
        return False
    t0 = ticks_ms()
    res = "ok"
    try:
        import M5
        spk = M5.Speaker
        if not spk.isRunning():
            BEEP["not_running"] += 1         # only count: tone() starts it itself
        vol = volume()
        if vol != spk.getVolume():
            spk.setVolume(vol)
        BEEP["volume"] = vol
        spk.tone(freq, ms)
        if not spk.isPlaying():
            BEEP["fail"] += 1
            res = "silent"
    except Exception as e:
        res = "error " + repr(e)[:60]
    BEEP["last"] = res
    BEEP["last_ms"] = ticks_diff(ticks_ms(), t0)
    if res == "ok":
        BEEP["ok"] += 1
        return True
    BEEP["silent"] += 1
    print("beep:", res)
    return False


def button_pressed(name):
    """The Tab5 has no buttons -> always False."""
    return False
