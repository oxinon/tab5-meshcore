"""
How the Tab5 is held: landscape as always, or upright with its right side at the top. There are only these two positions.

hal.accel() gives gravity in the plane of the display. A new position counts after STABLE equal readings, so that a push does not
turn the picture. In between, lying flat on a table, or upside down, the picture stays as it is; so it does without a sensor.
"""

import hal

POLL_MS = 200
STABLE = 3                  # readings, together 0.6 s
MIN_G = 0.5                 # flat on a table there is less than this in the plane of the display
CLEAR = 1.7                 # one direction has to be this much stronger: turned by more than 60 degrees
_S = {"seen": None, "n": 0, "errors": 0}


def position(right, up, total):
    """-> True (upright), False (landscape) or None (neither). In g, seen in landscape."""
    if not 0.75 < total < 1.3:                      # is being moved, or the sensor gives no values
        return None
    if right > MIN_G and right > CLEAR * abs(up):
        return True
    if up > MIN_G and up > CLEAR * abs(right):
        return False
    return None


def _read():
    if _S["errors"] >= 5:                           # no sensor: do not ask any more
        return None
    try:
        p = position(*hal.accel())
        _S["errors"] = 0
        return p
    except Exception as e:
        _S["errors"] += 1
        print("posture:", repr(e))
        return None


def poll():
    """Every POLL_MS. -> True or False as soon as the position is certain, otherwise None."""
    p = _read()
    if p is None or p != _S["seen"]:
        _S["seen"], _S["n"] = p, 0
    if p is None:
        return None
    _S["n"] += 1
    return p if _S["n"] >= STABLE else None


def at_boot(sleep_ms):
    """Position at the start, before the loop runs (at most 0.2 s). Landscape if it is not certain."""
    for _ in range(10):
        p = poll()
        if p is not None:
            return p
        sleep_ms(20)
    return False
