"""
Brightness of the display and volume of the speaker (config "levels", in percent), set in the web interface.

  brightness, volume   None = as the firmware has set them; volume 0 = silent
  locked               brightness while the display lock is closed and nobody touches the Tab5; 0 = off

apply(cfg) is called in every round of main.display_task and only writes what has changed. The volume is a factor in M5Unified,
the codec is not touched (see hal.beep).
"""

import M5

import display_lock
import hal

DEFAULT = {"brightness": None, "locked": 15, "volume": None}
RANGE = {"brightness": (5, 100), "locked": (0, 100), "volume": (0, 100)}      # never so dark that nobody finds the way back
_NOW = {"light": None, "volume": None}


def _raw(percent):
    return (percent * 255 + 50) // 100


def _percent(raw):
    return (raw * 100 + 127) // 255


def _of(cfg, key):
    v = (cfg.get("levels") or {}).get(key)
    return DEFAULT[key] if v is None else v


def _light():
    """Brightness for normal use, as the firmware set it if nothing is chosen."""
    if "normal" not in _NOW:
        _NOW["normal"] = M5.Lcd.getBrightness()
    return _NOW["normal"]


def apply(cfg):
    normal, volume = _light(), _of(cfg, "volume")
    b = _of(cfg, "brightness")
    light = normal if b is None else _raw(b)
    if display_lock.dimmed(cfg):
        light = min(light, _raw(_of(cfg, "locked")))
    if light != _NOW["light"]:
        _NOW["light"] = light
        M5.Lcd.setBrightness(light)
    if volume != _NOW["volume"]:
        _NOW["volume"] = volume
        hal.VOLUME[0] = None if volume is None else _raw(volume)


def dark():
    """Is the display off? Then the first touch only switches it on."""
    return _NOW["light"] == 0


def validate(new_cfg):
    k = new_cfg.get("levels")
    if k is None:
        return
    if not isinstance(k, dict):
        raise ValueError("levels: object expected")
    for key, (lo, hi) in RANGE.items():
        v = k.get(key)
        if v is None and key in k and DEFAULT[key] is None:
            continue
        if key in k and (not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi):
            raise ValueError("Brightness and volume must be between {} and {} %".format(lo, hi))


def to_json(cfg):
    b, v = _of(cfg, "brightness"), _of(cfg, "volume")
    return {"brightness": max(5, _percent(_light())) if b is None else b, "locked": _of(cfg, "locked"),
            "volume": _percent(hal.volume()) if v is None else v}


def change(cfg, d, save_now):
    """POST /api/levels {brightness, locked, volume}, each optional. ValueError = message for the browser."""
    old = cfg.get("levels")
    new = dict(old or DEFAULT)
    new.update({k: d[k] for k in RANGE if k in d})
    validate({"levels": new})
    cfg["levels"] = new
    try:
        save_now()
    except OSError as e:
        cfg["levels"] = old
        raise ValueError("could not be saved ({})".format(e))
    apply(cfg)
    if "volume" in d:
        hal.beep(2400, 160)             # to hear how loud it is
