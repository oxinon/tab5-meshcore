"""
Common state (network, start, running time) and the time functions for CPython/MicroPython
(auth.py, webserver.py, main.py read here).
"""

import time

if hasattr(time, "ticks_ms"):
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
    ticks_add = time.ticks_add
else:  # pragma: no cover - CPython (tests on the PC)
    def ticks_ms():
        return int(time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b


STATE = {
    "booting": True,
    # network as set up while booting (wifi_manager.setup / eth.start)
    "net": {"mode": None, "ip": None, "ssid": None, "fallback": False, "lan_ip": None, "sta_ok": False},
}

_up_ms = 0
_up_last = ticks_ms()


def uptime_s():
    """Seconds since the start (the overflow of ticks is added up; main calls this every 30 s)."""
    global _up_ms, _up_last
    now = ticks_ms()
    _up_ms += ticks_diff(now, _up_last)
    _up_last = now
    return _up_ms // 1000
