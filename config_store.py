"""Loads/saves the settings as JSON in /flash/config-meshcore.json.

config.json belongs to Tab5 Home and is only ever read: as long as there is no file of our own, network,
general settings and colours are taken from it. Going back to Tab5 Home therefore finds its settings untouched.

Structure:
  "web", "ap", "lan", "wifi", "general", "widgets", "display", "time"   -> system
  "app"      -> settings of the application; defaults in app.DEFAULT_CONFIG

IMPORTANT: keys that are not in the defaults are dropped when loading and saving. Every new setting therefore
has to be in DEFAULT_CONFIG (system) or app.DEFAULT_CONFIG (application) first, otherwise it is gone after saving.
Sections with free keys (e.g. a dictionary per device) are entered in FREE.
"""

import json
import os

import app
import app_info
import hal
import levels
import perf

_data_dir = None


def set_data_dir(path):
    """Set the data directory (PC/tests). On the device: /flash."""
    global _data_dir
    _data_dir = path.rstrip("/") or "/"


def data_dir():
    global _data_dir
    if _data_dir is None:
        try:
            os.stat("/flash")
            _data_dir = "/flash"
        except OSError:
            _data_dir = "."
    return _data_dir


def path(name):
    return data_dir() + "/" + name


FILE = "config-meshcore.json"       # our own settings
OTHER_FILE = "config.json"          # settings of the other Tab5 projects: read only, never write


COLOR_VARIANTS = ("blue", "red")

DEFAULT_CONFIG = {
    "web": {
        "color_variant": "blue",  # colour scheme of the web interface (menu at the top right), for all browsers
        "layout": "v2",
        "https": True,            # web interface over HTTPS (certificate in /flash/tls); takes effect after a restart
    },
    "ap": {
        "ssid": app_info.AP_SSID,
        "password": app_info.AP_PASSWORD,
        "channel": 6,
    },
    "lan": {
        # LAN Module PoE (W5500) on the M5-Bus of the Tab5, see eth.py (pins from hal.LAN_PINS)
        "enabled": True,
        "static": {"enabled": False, "ip": "", "netmask": "255.255.255.0", "gateway": "", "dns": ""},
        "cs": 52,
        "rst": 48,
        "int": 51,
        # DHCP on the W5500 takes 6-31 s depending on the switch (measured); if the address comes later,
        # main.net_task still takes it and switches the emergency access point off
        "timeout_s": 20,
        "bus_power": True,
    },
    "wifi": {
        "mode": "off",            # "ap" | "sta" | "off" (LAN only; without a LAN address the emergency access point starts)
        "ssid": "",
        "password": "",
        "ntp_at_boot": True,
        "static": {"enabled": False, "ip": "", "netmask": "255.255.255.0", "gateway": "", "dns": ""},
    },
    "general": {
        "name": "",               # name of the device (header, display); empty = host name
        "start_screen": "clock",
        "cycle_seconds": 0,       # 0 = no automatic change of pages
        "utc_offset": 1,
        "dst_auto": True,
        "hour24": True,
        "show_seconds": True,
    },
    # PIN on the display for everything except the clock page, see display_lock.py (the PIN itself is in lock.json)
    "lock": {
        "enabled": False,
        "minutes": 5,             # without a touch or key until it locks again
        "messages": False,        # show the latest messages on the clock page while locked
    },
    "levels": levels.DEFAULT,     # brightness and volume in percent, see levels.py
    "time": {
        "ntp_server": "",         # empty = pool.ntp.org; in an own network e.g. the IP address of a time server
    },
    # Clock page: show the logo, way of drawing (auto = firmware, python = fallback);
    # split = logo and time on the left, node and latest messages on the right
    "widgets": {"clock": {"show_logo": True, "logo_mode": "auto", "split": True}},
    "display": {
        "gamma": "auto",
        "rotation": "auto",
        "theme": {
            "preset": "standard",
            "background": "#000000", "text": "#EEF0F2", "text_dim": "", "text_faint": "", "button": "",
            "accent": "#C9A15A", "good": "#7FAE7A", "warning": "#F5B942", "alarm": "#FF5555",
        },
    },
    "app": app.DEFAULT_CONFIG,
}

# Defaults: the pins come from hal.py
DEFAULT_CONFIG["lan"]["cs"] = hal.LAN_PINS["cs"]
DEFAULT_CONFIG["lan"]["rst"] = hal.LAN_PINS["rst"]
DEFAULT_CONFIG["lan"]["int"] = hal.LAN_PINS["int"]

# Sections with free keys (not filtered against the defaults)
FREE = tuple(app.FREE_KEYS)


def _deep_merge(base, override):
    """Merge override into base. Only keys that exist in base (except in FREE)."""
    for k, v in override.items():
        if k not in base:
            continue
        if k in FREE and isinstance(v, dict):
            base[k] = v
        elif isinstance(v, dict) and isinstance(base[k], dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def _migrate(saved):
    """Adapt settings of other projects or older versions."""
    wifi = saved.get("wifi")
    if isinstance(wifi, dict) and wifi.get("mode") not in ("ap", "sta", "off"):
        wifi["mode"] = "ap"
    if hasattr(app, "migrate"):
        app.migrate(saved)


def defaults():
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _read(name):
    try:
        with open(path(name)) as f:
            saved = json.load(f)
        return saved if isinstance(saved, dict) else None
    except (OSError, ValueError):
        return None


def load_config():
    cfg = defaults()
    saved = _read(FILE)
    if saved is None:
        saved = _read(OTHER_FILE)
        if saved is not None:
            saved.pop("app", None)      # application settings of the other project
    if saved is not None:
        _migrate(saved)
        _deep_merge(cfg, saved)
    return cfg


def save_config(cfg):
    """Save atomically (first .tmp, then rename): a power failure leaves the old file in place."""
    clean = _deep_merge(defaults(), cfg)
    target = path(FILE)
    tmp = target + ".tmp"
    txt = json.dumps(clean)             # one write (json.dump writes many small pieces)
    perf.begin("flash:config")
    t0 = hal.ticks_ms()
    with open(tmp, "w") as f:
        f.write(txt)
    try:
        os.remove(target)
    except OSError:
        pass
    os.rename(tmp, target)
    perf.flash("config", t0)
    return clean
