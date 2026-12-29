"""
Display lock: every page except the clock needs a PIN on the display.

Settings (config "lock"): enabled, minutes (without a touch or key until it locks again), messages (show the latest
messages on the clock page while locked). The PIN is only stored as a salted hash in lock.json, never in the settings.
Locked after every start. It protects the display, not the memory: over USB everything on the Tab5 can be read.
Forgotten: set a new PIN in the web interface (page System), or delete /flash/lock.json over USB.

main.display_task: gate() says which page may be shown, check() locks after the time has passed.
The page with the keypad is PAGE; it is not in the navigation.
"""

import json
import os

import auth
import config_store
import display as disp
import gfx
import hal

PAGE = "pin"
FILE = "lock.json"
ITER = 200                          # ~10 ms on the Tab5; more would not help a PIN with a few digits
MIN_DIGITS, MAX_DIGITS = 4, 8
MAX_MINUTES = 240
AWAKE_MS = 10000                    # locked: bright for so long after a touch (the keypad always)
PAD_IDLE_MS = 30000                 # keypad without a touch: back to the clock
WHO = "display"                     # name for the failed attempts in auth
KEYS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "DEL", "0", "OK")

_S = {"open": False, "last": 0, "awake": True, "want": "clock", "text": "", "wrong": False, "pad": False, "pressed": None}
_PIN = [None]                       # content of lock.json, {} = no PIN
_DRAWN = {}


# ---------------------------------------------------------------------
# PIN and state
# ---------------------------------------------------------------------
def _pin():
    if _PIN[0] is None:
        try:
            with open(config_store.path(FILE)) as f:
                p = json.load(f)
            _PIN[0] = p if p.get("hash") and p.get("salt") else {}
        except (OSError, ValueError, AttributeError):
            _PIN[0] = {}
    return _PIN[0]


def has_pin():
    return bool(_pin())


def check_pin(pin):
    if not MIN_DIGITS <= len(pin) <= MAX_DIGITS or any([c not in "0123456789" for c in pin]):
        raise ValueError("The PIN must have {} to {} digits".format(MIN_DIGITS, MAX_DIGITS))


def set_pin(pin):
    """Store a new PIN and lock."""
    check_pin(pin)
    salt = auth._hex(auth._rand(16))
    p = {"salt": salt, "hash": auth._hash(pin, salt, ITER), "iter": ITER}
    target = config_store.path(FILE)
    with open(target + ".tmp", "w") as f:
        json.dump(p, f)
    try:
        os.remove(target)
    except OSError:
        pass
    os.rename(target + ".tmp", target)
    _PIN[0] = p
    auth._fails.pop(WHO, None)
    lock()


def lock():
    _S.update(open=False, text="", wrong=False)


def used():
    """A touch or a key: the time starts again."""
    _S.update(last=hal.ticks_ms(), awake=True)


def idle_ms():
    return hal.ticks_diff(hal.ticks_ms(), _S["last"])


def settings(cfg):
    return cfg.get("lock") or {}


def enabled(cfg):
    return bool(settings(cfg).get("enabled")) and has_pin()


def locked(cfg):
    return enabled(cfg) and not _S["open"]


def check(cfg):
    """Lock when the time has passed. -> locked?"""
    if not enabled(cfg):
        _S["open"] = False              # switched on again: locked at once
        return False
    if _S["open"] and idle_ms() >= settings(cfg).get("minutes", 5) * 60000:
        lock()
    return not _S["open"]


def dimmed(cfg):
    """Locked and nobody there? Remembered until the next touch, because hal.ticks_diff only covers some days."""
    if _S["awake"] and idle_ms() >= (PAD_IDLE_MS if _S["pad"] else AWAKE_MS):
        _S["awake"] = False
    return locked(cfg) and not _S["awake"]


def hides_messages(cfg):
    return locked(cfg) and not settings(cfg).get("messages")


def gate(name, cfg):
    """Page that is shown when `name` is wanted: the keypad if it is locked."""
    _S["pad"] = name != "clock" and locked(cfg)
    if not _S["pad"]:
        return name
    _S.update(want=name, text="", wrong=False, pressed=None)
    return PAGE


def wanted():
    return _S["want"]


def _unlock():
    """Check what was typed. -> answer for main.display_task as from screens.touch"""
    if not _S["text"] or auth.locked_s(WHO):
        return True
    p = _pin()
    ok = bool(p) and auth._same(auth._hash(_S["text"], p["salt"], int(p.get("iter", ITER))), p["hash"])
    _S.update(text="", wrong=not ok, open=ok)
    if not ok:
        auth._fail(WHO)
        return True
    auth._fails.pop(WHO, None)
    used()
    return "goto", _S["want"]


def validate(new_cfg):
    k = new_cfg.get("lock")
    if k is None:
        return
    if not isinstance(k, dict):
        raise ValueError("lock: object expected")
    n = k.get("minutes", 5)
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_MINUTES:
        raise ValueError("The display can lock after 1 to {} minutes".format(MAX_MINUTES))
    for f in ("enabled", "messages"):
        if f in k:
            k[f] = bool(k[f])


def to_json(cfg):
    k = settings(cfg)
    return {"enabled": bool(k.get("enabled")), "minutes": k.get("minutes", 5), "messages": bool(k.get("messages")), "has_pin": has_pin()}


def change(cfg, d, save_now):
    """POST /api/lock {enabled, minutes, messages, pin}; without pin the old one stays. ValueError = message for the browser."""
    new = dict(settings(cfg))
    new.update({k: d[k] for k in ("enabled", "minutes", "messages") if k in d})
    validate({"lock": new})
    pin = str(d.get("pin") or "")
    if pin:
        check_pin(pin)
    elif new.get("enabled") and not has_pin():
        raise ValueError("Please set a PIN first")
    old = cfg.get("lock")
    cfg["lock"] = new
    try:
        save_now()
        if pin:
            set_pin(pin)
    except OSError as e:
        cfg["lock"] = old
        raise ValueError("could not be saved ({})".format(e))


# ---------------------------------------------------------------------
# Page with the keypad
# ---------------------------------------------------------------------
def arrange(portrait):
    """Places on the screen, called by screens.arrange()."""
    global TEXT_X, TEXT_Y, TEXT_W, PAD
    if portrait:
        TEXT_X, TEXT_Y, TEXT_W = 60, 110, 600
        x0, y0, w, h, gap = 60, 420, 192, 156, 12
    else:
        TEXT_X, TEXT_Y, TEXT_W = 60, 140, 560
        x0, y0, w, h, gap = 700, 84, 168, 124, 12
    PAD = [(x0 + i % 3 * (w + gap), y0 + i // 3 * (h + gap), w, h) for i in range(12)]
    _DRAWN.clear()


def _new(key, sig):
    if _DRAWN.get(key) == sig:
        return False
    _DRAWN[key] = sig
    return True


def draw(d, full):
    """Generator; only what has changed is drawn again."""
    x, y, w = TEXT_X, TEXT_Y, TEXT_W
    if full:
        _DRAWN.clear()
        d.text("Display locked", x, y, disp.FG, size="large", bg=disp.BLACK)
        yield
        d.text("PIN forgotten? Web UI, page System", x, y + 236, disp.FG_DIM, size="small", bg=disp.BLACK)
        yield
    n = len(_S["text"])
    if _new("text", n):
        d.round_rect(x, y + 84, x + w, y + 164, 12, disp.BUTTON)
        for i in range(n):
            d.circle_fill(x + 44 + i * 62, y + 124, 12, disp.ACCENT)
        yield
    wait = auth.locked_s(WHO)
    note = ("Too many attempts, wait {} s".format(wait), disp.ALERT_RED) if wait else \
        ("Wrong PIN", disp.ALERT_RED) if _S["wrong"] else ("Enter the PIN", disp.FG_DIM)
    if _new("note", note):
        d.clear_rect(x, y + 184, w, 36)
        d.text(note[0], x, y + 184, note[1], size="small", bg=disp.BLACK)
        yield
    for i, k in enumerate(KEYS):
        on = k == _S["pressed"]
        if _new(i, on):
            bx, by, bw, bh = PAD[i]
            if k == "OK":
                fill = disp.FG if on else disp.ACCENT
            else:
                fill = disp.ACCENT if on else disp.BUTTON if len(k) == 1 else gfx.CARD
            d.round_rect(bx, by, bx + bw, by + bh, 14, fill)
            d.text_middle("Del" if k == "DEL" else k, bx + bw // 2, by + bh // 2,
                          gfx.ink(fill) if on or k == "OK" else disp.FG, size="medium")
            yield
    _S["pressed"] = None                # the next refresh (screens._released) takes the highlight away again


def _press(k):
    _S["pressed"] = k
    if k == "OK":
        return _unlock()
    if auth.locked_s(WHO):
        return True
    _S["wrong"] = False
    if k == "DEL":
        _S["text"] = _S["text"][:-1]
    elif len(_S["text"]) < MAX_DIGITS:
        _S["text"] += k
    return True


def touch(x, y):
    for k, box in zip(KEYS, PAD):
        if gfx.hit(box, x, y, 5):
            return _press(k)
    return False


def key(k):
    """Key of a USB keyboard."""
    if k == "ESC":
        return "goto", "clock"
    k = {"ENTER": "OK", "BACKSPACE": "DEL"}.get(k, k)
    return _press(k) if k in KEYS else False


arrange(False)
