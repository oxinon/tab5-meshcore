"""
Load of the asyncio loop: a task sleeps 100 ms and measures how much later it gets its turn.
Larger delays show that something blocks (calculation, display, TLS handshake). Result in
/api/status ("perf"); draw_max_ms = longest piece of drawing per display page.
"""

import time

import hal

try:
    import gc as _gc
    _gc.mem_alloc                     # MicroPython only; CPython (PC) does not have it
except (ImportError, AttributeError):  # pragma: no cover
    _gc = None

if hasattr(time, "ticks_ms"):
    _ms, _diff = time.ticks_ms, time.ticks_diff
else:  # pragma: no cover
    def _ms():
        return int(time.monotonic() * 1000)

    def _diff(a, b):
        return a - b

_S = {"lag_max_ms": 0, "lag_avg_ms": 0.0, "lag_now_ms": 0, "over_50": 0, "n": 0, "since_max": 0,
      "alloc_kb_s": 0.0, "gc_per_min": 0.0, "_a": None, "_t": None, "_gc": 0, "_bytes": 0}


_ACT = ["", 0]                       # zuletzt begonnener Ablauf (Name, ticks_ms)
STALLS = []                          # [uptime_s, delay ms, what ran at its beginning, ms in it, what ran next]
LAG50 = {}                           # what -> [count, longest ms, sum ms] of all delays > 50 ms
RECENT50 = []                        # the last 20 delays > 50 ms, structure as STALLS
_N50 = 20
_HN = 16
_HIST = [["", 0] for _ in range(_HN)]  # ring of the last activities with their beginning (without allocating)
_HI = [0]
FLASH = {}                           # file -> [count, longest ms, last ms] of the writes


def begin(name):
    """Report the beginning of an activity (display page, request, saving, web ...). A delay of the loop
    is assigned to what was running when it BEGAN (not to what got its turn first afterwards)."""
    t = _ms()
    _ACT[0] = name
    _ACT[1] = t
    i = (_HI[0] + 1) % _HN
    h = _HIST[i]
    h[0] = name
    h[1] = t
    _HI[0] = i


def flash(name, t0):
    """Report the end of a flash write (t0 = ticks_ms before writing) -> duration in ms."""
    ms = _diff(_ms(), t0)
    f = FLASH.get(name)
    if f is None:
        FLASH[name] = [1, ms, ms]
    else:
        f[0] += 1
        f[2] = ms
        if ms > f[1]:
            f[1] = ms
    return ms


def _at(t):
    """(activity, ms in it, next activity) at the time t from the ring."""
    i = _HI[0]
    nxt = ""
    for _ in range(_HN):
        h = _HIST[i]
        if h[0] and _diff(t, h[1]) >= 0:
            return h[0], _diff(t, h[1]), nxt
        nxt = h[0]
        i = (i - 1) % _HN
    return "?", 0, nxt


_DRAW = {}                            # page -> longest piece of drawing [ms] (since the start)


def draw(name, ms):
    """Report the duration of a piece of drawing of the display loop (between two yields)."""
    if ms > _DRAW.get(name, -1):
        _DRAW[name] = ms


_STEP = {}                            # page -> [ms, number of the step, full] of the longest single step


def draw_step(name, i, ms, full):
    """Duration of a single step (between two yields of the generator of the page)."""
    s = _STEP.get(name)
    if s is None or ms > s[0]:
        _STEP[name] = [ms, i, full]


def summary():
    return {"stalls": [list(x) for x in STALLS], "flash": {k: list(v) for k, v in FLASH.items()}, "draw_max_ms": dict(_DRAW), "draw_step_max": dict(_STEP), "lag_max_ms": _S["lag_max_ms"], "lag_avg_ms": round(_S["lag_avg_ms"], 1),
            "lag_now_ms": _S["lag_now_ms"], "over_50ms": _S["over_50"],
            "lag50_by": {k: list(v) for k, v in LAG50.items()}, "lag50_recent": [list(x) for x in RECENT50],
            "alloc_kb_s": round(_S["alloc_kb_s"], 1), "gc_per_min": round(_S["gc_per_min"], 1)}


def hb_line(up_s, free, lan, since_s):
    """Heartbeat line for the USB console: "hb <running time s> <free heap> lan=<IP>/<status>"
    and the stalls > 100 ms since since_s (at most 3) as "stall=<ms>@<activity>+<ms in it>><next>"."""
    parts = ["hb", str(up_s), str(free), "lan=" + lan]
    n = 0
    for x in STALLS:
        if x[0] >= since_s:
            n += 1
    for x in STALLS[len(STALLS) - min(n, 3):] if n else ():
        parts.append("stall={}ms@{}+{}>{}".format(x[1], x[2], x[3], x[4]))
    return " ".join(parts)


def _heap(now):
    """Allocation rate and garbage collections.
    If mem_alloc falls between two samples (every 10 s), at least one collection ran; otherwise
    the growth counts. Average over 60 s (lower limit: two collections per sample count as one)."""
    if _gc is None:
        return
    a = _gc.mem_alloc()
    if _S["_a"] is not None:
        if a < _S["_a"]:
            _S["_gc"] += 1
        else:
            _S["_bytes"] += a - _S["_a"]
    _S["_a"] = a
    if _S["_t"] is None:
        _S["_t"] = now
    el = _diff(now, _S["_t"])
    if el >= 60000:
        _S["alloc_kb_s"] = _S["_bytes"] / el
        _S["gc_per_min"] = _S["_gc"] * 60000.0 / el
        _S["_t"], _S["_gc"], _S["_bytes"] = now, 0, 0


def _lag(lag, due):
    """Assign a delay > 50 ms: what was running when the loop should have gone on at the time
    due. Per activity [count, longest, sum]; from 100 ms on also in STALLS."""
    _S["over_50"] += 1
    name, into, nxt = _at(due)
    rec = [_ms() // 1000, lag, name, into, nxt]
    g = LAG50.get(name)
    if g is None:
        if len(LAG50) < 40:
            LAG50[name] = [1, lag, lag]
    else:
        g[0] += 1
        g[2] += lag
        if lag > g[1]:
            g[1] = lag
    RECENT50.append(rec)
    if len(RECENT50) > _N50:
        RECENT50.pop(0)
    if lag > 100:
        STALLS.append(rec)
        if len(STALLS) > 12:
            STALLS.pop(0)


FEED = [None]                        # lan_guard.feed (watchdog), set by main


async def run():
    while True:
        t0 = _ms()
        await hal.sleep_ms(100)
        if FEED[0] is not None:
            FEED[0]()
        lag = max(0, _diff(_ms(), t0) - 100)
        _S["lag_now_ms"] = lag
        if _S["n"] % 100 == 0:          # gc.mem_alloc() takes ~12 ms (Tab5): only every 10 s
            begin("perf_heap")
            _heap(_ms())
        _S["n"] += 1
        _S["lag_avg_ms"] += (lag - _S["lag_avg_ms"]) * 0.02
        if lag > 50:
            _lag(lag, hal.ticks_add(t0, 100))
        # maximum of the last ~10 min (6000 measurements)
        _S["since_max"] += 1
        if lag >= _S["lag_max_ms"] or _S["since_max"] > 6000:
            _S["lag_max_ms"] = lag
            _S["since_max"] = 0
