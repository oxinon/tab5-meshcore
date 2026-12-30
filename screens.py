"""
Pages of the Tab5 (1280x720 landscape or 720x1280 upright, see arrange()): frame, system pages and distribution to the application.

Layout:
  0 .. TOP          status bar: name, page, note, LAN, WiFi, Bluetooth, battery, time (drawn again only on changes)
  TOP .. NAV_Y      content of the page
  NAV_Y .. HEIGHT   navigation: one touch field per page (upright: two rows of three)

Pages (active_screens):
  clock        clock with logo, start page
  ...          pages of the application (app_screens.ORDER)
  pin          keypad of the display lock (display_lock.py), not in the navigation
  system       network on the left (LAN, WiFi, HTTPS, clock/NTP), device on the right (firmware, running time,
               memory, delay of the loop, battery, login), address of the web interface at the bottom

draw_gen(d, name, cfg, full) draws the content in pieces (generator; full=False = only refresh values
without clearing), touch(name, x, y, cfg) passes a touch to the page.
Texts on the device: English (fonts of the firmware are ASCII only).
"""

import auth
import ble_port
import display as disp
import display_lock
import eth
import gfx
import hal
import perf
import usb_keyboard
import live_state
import ntp_clock
import app
import app_info
import app_screens
import wifi_page

try:
    import logo as logo_mod
except Exception:  # pragma: no cover
    logo_mod = None

TOP = 64                 # height of the status bar
BAR_TEXT, BAR_CHIP = 18, 12     # status bar: y of texts and chips, so that their middle is the one of the symbols
CLEAR_STRIPS = 4         # clear the content in 4 strips (~5 ms each instead of 25 ms in one go)
# Position of the clock (also for the logo preview of the web interface, /api/logo)
CLOCK = {"zone_y0": TOP, "time_px": 144, "time_y": 296, "date_px": 40, "date_y": 470}

SYSTEM_TAIL = ("system",)
TITLES = {"clock": "Clock", "system": "System", display_lock.PAGE: "PIN"}


def arrange(portrait):
    """Sizes and places for landscape or upright, in all modules that draw. Afterwards draw everything again."""
    _arrange(portrait)
    app_screens.arrange(portrait)
    display_lock.arrange(portrait)


def turn(d, portrait):
    """The Tab5 has been turned: empty screen in the new position. Then draw the page completely."""
    d.turn(portrait)
    arrange(portrait)
    d.clear(disp.BLACK)


def _arrange(portrait):
    global WIFI_BTN, SYS_BOX, PORTRAIT, W, H, NAV_H, NAV_Y, CONTENT_H, CLOCK_DY
    PORTRAIT = bool(portrait)
    W, H, NAV_H = (720, 1280, 156) if portrait else (1280, 720, 84)
    NAV_Y = H - NAV_H                           # 636, upright 1124
    # page System: tiles network, device, address of the web interface; the button opens wifi_page
    SYS_BOX = [(16, TOP + 13, 688, 420), (16, TOP + 445, 688, 420), (16, TOP + 877, 688, 170)] if portrait else \
        [(16, TOP + 13, 618, 420), (646, TOP + 13, 618, 420), (16, TOP + 445, 1248, 115)]
    WIFI_BTN = (468, TOP + 977, 220, 56) if portrait else (1028, TOP + 474, 220, 58)
    CONTENT_H = NAV_Y - TOP                     # 572, upright 1060
    SPLIT.update({"lx": 16, "lw": 688, "y0": TOP + 12, "y1": TOP + 492} if portrait else
                 {"lx": 24, "lw": 600, "y0": TOP + 16, "y1": NAV_Y - 16})
    CLOCK_DY = 200 if portrait else 0
    _BAR["key"] = None


def active_screens():
    """Pages in the order of the navigation."""
    return ["clock"] + list(app_screens.ORDER) + list(SYSTEM_TAIL)


def cycle_screens():
    """Pages of the automatic change: without those that load something from the internet when they are shown."""
    skip = getattr(app_screens, "NO_CYCLE", ())
    return [n for n in active_screens() if n not in skip]


def shows_seconds(name, cfg):
    """Does the page show seconds? Then main.py refreshes it every second."""
    if name == "clock":
        return bool((cfg.get("general") or {}).get("show_seconds", True))
    if name == display_lock.PAGE:               # seconds to wait after wrong attempts
        return True
    return name not in SYSTEM_TAIL and app_screens.shows_seconds(name)


def title(name):
    return TITLES.get(name) or getattr(app_screens, "TITLES", {}).get(name) or name.title()


# ---------------------------------------------------------------------
# Statusleiste
# ---------------------------------------------------------------------
_BAR = {"key": None}


def wifi_state(net):
    """State for the WiFi symbol: 'sta' (connected), 'wait' (station connects again), 'ap' or 'off'."""
    mode = net.get("mode")
    if mode == "sta":
        return "sta" if net.get("sta_ok") and net.get("ip") else "wait"
    if mode == "ap" or net.get("fallback"):
        return "ap"
    return "off"


def lan_state():
    """State for the LAN symbol: 'up' (IP), 'link' (cable, no IP) or 'off';
    None without LAN module (not found at the start) or LAN switched off -> no symbol."""
    return eth.lan_state()


# Symbols of the status bar,
# pixels without magnification, (x, y) = upper left.
def battery_icon(d, x, y, level, charging):
    """Battery 32x16 with fill level; flash while charging."""
    d.rect(x, y, 30, 16, disp.FG_DIM)
    d.rect(x + 30, y + 5, 3, 6, disp.FG_DIM, fill=True)
    if level is None:
        d.text_centered("?", x + 15, y - 1, disp.FG_DIM, size="small")
        return
    col = disp.UP if level > 50 else (disp.AMBER if level > 20 else disp.ALERT_RED)
    w = max(1, 26 * min(100, max(0, level)) // 100)
    d.rect(x + 2, y + 2, w, 12, col, fill=True)
    if charging:
        d.triangle(x + 17, y + 1, x + 10, y + 9, x + 15, y + 9, disp.INK)
        d.triangle(x + 13, y + 15, x + 20, y + 7, x + 15, y + 7, disp.INK)


def wifi_icon(d, x, y, state):
    """WiFi arcs 26x20. state: 'sta' green | 'wait' yellow (connects again) | 'ap' | 'off'."""
    col = disp.UP if state == "sta" else (disp.AMBER if state == "wait" else
                                          (disp.ACCENT if state == "ap" else disp.FG_FAINT))
    cx, cy = x + 13, y + 19
    d.circle_fill(cx, cy - 2, 3, col)
    for r0, r1 in ((8, 11), (15, 18)):
        d.arc(cx, cy, r0, r1, 225, 315, col)
    if state == "off":
        d.line(x + 2, y + 2, x + 24, y + 20, disp.ALERT_RED)


def bluetooth_icon(d, x, y, state):
    """Bluetooth sign 14x20. state: 'on' green (node connected) | 'wait' yellow (connects, searches) | 'off'."""
    col = disp.UP if state == "on" else (disp.AMBER if state == "wait" else disp.FG_FAINT)
    points = ((1, 5), (12, 15), (7, 20), (7, 0), (12, 5), (1, 15))
    for i in range(5):
        (x0, y0), (x1, y1) = points[i], points[i + 1]
        for k in (0, 1):                       # two pixels wide
            d.line(x + x0 + k, y + y0, x + x1 + k, y + y1, col)
    if state == "off":
        d.line(x - 3, y, x + 17, y + 20, disp.ALERT_RED)


def lan_icon(d, x, y, state):
    """Network socket 24x18. state: 'up' (IP) | 'link' (cable, no IP) | 'off'."""
    col = disp.UP if state == "up" else (disp.AMBER if state == "link" else disp.FG_FAINT)
    d.rect(x, y + 4, 24, 14, col, fill=True)
    d.rect(x + 6, y, 12, 5, col, fill=True)
    for i in range(4):
        d.rect(x + 4 + i * 5, y + 7, 2, 5, disp.INK, fill=True)
    if state == "off":
        d.line(x, y, x + 24, y + 18, disp.ALERT_RED)


_CHG = [None, False]        # ticks_ms of the last request, charging (ask the PMIC at most every 10 s)


def _charging():
    now = hal.ticks_ms()
    if _CHG[0] is None or hal.ticks_diff(now, _CHG[0]) >= 10000:
        _CHG[0] = now
        _CHG[1] = hal.charging()
    return _CHG[1]


def status_bar(d, cfg, name, force=False):
    """Draw the status bar if something has changed (or force). -> True = drawn."""
    general = cfg.get("general") or {}
    lt, _dst = ntp_clock.local_time(cfg)
    hh, mm = lt[3], lt[4]
    if not general.get("hour24", True):
        hh = hh % 12 or 12
    clock = "{:02d}:{:02d}".format(hh, mm) if ntp_clock.is_synced() else "--:--"
    f, w = app.alarm_counts()
    lan = lan_state()
    bat = hal.battery()[0]
    chg = _charging() if bat is not None else False
    wifi = wifi_state(live_state.STATE.get("net") or {})
    bt = ble_port.state()
    note = app.bar_note()                      # short text of the application, e.g. unread messages
    closed = display_lock.locked(cfg)
    key = (name, closed, clock, f, w, note, lan, bat, chg, wifi, bt, disp.themed(disp.BLACK))
    if key == _BAR["key"] and not force:
        return False
    _BAR["key"] = key
    d.clear_rect(0, 0, W, TOP - 2)
    site = general.get("name") or ""
    where = (site + "  /  " if site else "") + title(name)
    if not PORTRAIT:
        d.text(app_info.TITLE, 28, BAR_TEXT, disp.ACCENT, size="small", bg=disp.BLACK)
        d.text(where, 28 + d.text_width(app_info.TITLE, "small") + 20, BAR_TEXT, disp.FG_DIM, size="small", bg=disp.BLACK)
    # right: time, then from the right battery with percent, Bluetooth, WiFi, LAN
    xr = W - 28
    d.text_right(clock, xr, BAR_TEXT, disp.FG, size="small", bg=disp.BLACK)
    xr -= d.text_width("00:00", "small") + 32  # fixed widths: the symbols stay where they are when the numbers change
    yc = (TOP - 2) // 2                        # middle of the bar; symbols around the middle
    xr -= d.text_width("100%", "small")
    if bat is not None:
        d.text("{}%".format(bat), xr, BAR_TEXT, disp.FG_DIM, size="small", bg=disp.BLACK)
    xr -= 6 + 34
    battery_icon(d, xr, yc - 8, bat, chg)
    xr -= 32
    bluetooth_icon(d, xr, yc - 10, bt)
    xr -= 40
    wifi_icon(d, xr, yc - 11, wifi)
    if wifi == "ap":
        d.text_right("AP", xr - 8, BAR_TEXT, disp.ACCENT, size="small", bg=disp.BLACK)
        xr -= 8 + d.text_width("AP", "small")
    if lan is not None:
        xr -= 38
        lan_icon(d, xr, yc - 9, lan)
    xr -= 32
    # Alarme
    if f or w:
        parts = []
        if f:
            parts.append("{} fault{}".format(f, "s" if f != 1 else ""))
        if w:
            parts.append("{} warning{}".format(w, "s" if w != 1 else ""))
        xr = gfx.chip(d, xr, BAR_CHIP, " / ".join(parts), disp.ALERT_RED if f else disp.AMBER) - 12
    if note:
        xr = gfx.chip(d, xr, BAR_CHIP, note, disp.ACCENT) - 12
    if closed:
        xr = gfx.chip(d, xr, BAR_CHIP, "Locked", disp.FG_DIM) - 12
    if PORTRAIT:                               # less room: only the page, as long as the symbols allow
        d.text(_fit(d, where, "small", xr - 24), 24, BAR_TEXT, disp.ACCENT, size="small", bg=disp.BLACK)
    d.hline(0, TOP - 1, W, disp.ACCENT_DIM)
    return True


# ---------------------------------------------------------------------
# Navigation at the bottom
# ---------------------------------------------------------------------
def _tabs():
    names = active_screens()
    n = (len(names) + 1) // 2 if PORTRAIT else len(names)       # in one row
    tw = (W - 16) // n
    return [(nm, (8 + i % n * tw + 4, NAV_Y + 10 + i // n * 74, tw - 8, 66)) for i, nm in enumerate(names)]


def nav_bar(d, active):
    """Draw the navigation (at every change of the page, ~10-20 ms)."""
    if active == display_lock.PAGE:
        active = display_lock.wanted()
    d.clear_rect(0, NAV_Y, W, NAV_H)
    d.hline(0, NAV_Y, W, disp.FG_FAINT)
    # button area in a colour of its own (role "button"), text in the text colour; the active page
    # in the accent colour with dark text
    for nm, box in _tabs():
        x, y, w, h = box
        label = _fit(d, title(nm), "small", w - 16)
        if nm == active:
            d.round_rect(x, y, x + w, y + h, 12, disp.ACCENT)
            d.text_middle(label, x + w // 2, y + h // 2, gfx.ink(disp.ACCENT), size="small")
        else:
            d.round_rect(x, y, x + w, y + h, 12, disp.BUTTON)
            d.text_middle(label, x + w // 2, y + h // 2, disp.FG, size="small")


def on_nav(name):
    """Page chosen in the navigation: the application may close its sub-pages."""
    wifi_page.close()
    f = getattr(app_screens, "on_nav", None)
    if f is not None:
        f(name)


def _released(r):
    """Keypad: soon after a press draw the key as usual again."""
    if r is True:
        REFRESH_AT[0] = hal.ticks_add(hal.ticks_ms(), 150)
    return r


def resumable(name):
    """May a refresh of this page be interrupted without drawing it completely again?"""
    return name == display_lock.PAGE or name == "system" and wifi_page.is_open() or name in getattr(app_screens, "RESUMABLE", ())


def nav_hit(x, y):
    """Name of the page under the touch point in the navigation or None."""
    if y < NAV_Y:
        return None
    for nm, box in _tabs():
        if gfx.hit(box, x, y, pad=4):
            return nm
    return None


# ---------------------------------------------------------------------
# Clock with logo (start page)
# ---------------------------------------------------------------------
_tab_widths, _tab_sum, _draw_tabular = gfx.tab_widths, gfx.tab_sum, gfx.draw_tabular
_wrap, _fit = gfx.wrap, gfx.fit
WEEKDAYS = gfx.WEEKDAYS

def _clock(d, cfg, full):
    if ((cfg.get("widgets") or {}).get("clock") or {}).get("split", True):
        yield from _clock_split(d, cfg, full)
    else:
        yield from _clock_full(d, cfg, full)


# ---- Clock page split: logo and time on the left, node and latest messages on the right (app_screens.clock_cards) ----
CARD, CARD_LINE = gfx.CARD, gfx.CARD_LINE
BASE72 = 43               # baseline of the font "DejaVu72" below its upper edge: on the Tab5 it is in fact
                          # Montserrat 48 (font table of UIFlow2, line_height 52 - base_line 9); digits stand on it
SEC_DY = 62               # seconds (72 px) this far below the upper edge of the large time
LEFT_BG = disp.BLACK      # left tile (logo + clock): background of the colour scheme
SPLIT = {"logo_h": 150}   # and the place of the left (upright: upper) tile, see arrange()
_TIME = {"hm": None, "sec": None}       # drawn last: only what has changed is drawn again (144 px digits ~15 ms each)


def _clock_split(d, cfg, full):
    S = SPLIT
    lx, lw, y0, y1 = S["lx"], S["lw"], S["y0"], S["y1"]
    cx = lx + lw // 2
    clk = (cfg.get("widgets") or {}).get("clock") or {}
    inf = logo_mod.info_cached() if (logo_mod is not None and clk.get("show_logo", True)) else None
    time_y = y0 + 210 if inf else y0 + 150
    if full:
        _TIME["hm"] = _TIME["sec"] = None
        # left tile with a black ground and a fine frame: the firmware draws the logo (on black)
        # directly -- on a grey ground Python would have to convert every picture first (800x180: seconds)
        d.round_rect(lx + 2, y0 + 2, lx + lw - 2, y1 - 2, 14, LEFT_BG)
        yield
        d.round_frame(lx, y0, lx + lw, y1, 16, CARD_LINE)       # only the frame (filling the area: +17 ms)
        yield
        if inf:
            k = min(1.0, (lw - 40) / inf["w"], S["logo_h"] / inf["h"])
            w_, h_ = int(inf["w"] * k), int(inf["h"] * k)
            yield from logo_mod.blend_steps(inf, disp.themed(LEFT_BG))   # colour scheme: one line per step
            logo_mod.draw(d.target, lx + (lw - w_) // 2, y0 + 16 + (S["logo_h"] - h_) // 2,
                          clk.get("logo_mode", "auto"), inf, bg=disp.themed(LEFT_BG), scale=k)
            yield
            d.hline(lx + 40, y0 + 186, lw - 80, CARD_LINE)
            yield
    # Time: HH:MM large, seconds smaller beside it
    general = cfg.get("general") or {}
    lt, dst = ntp_clock.local_time(cfg)
    year, month, mday, hour, minute, second, weekday = lt[:7]
    ampm = ""
    hh = hour
    if not general.get("hour24", True):
        ampm = "AM" if hour < 12 else "PM"
        hh = hour % 12 or 12
    hm = "{:02d}:{:02d}".format(hh, minute)
    sec = ":{:02d}".format(second) if general.get("show_seconds", True) else ""
    tw = _tab_sum(d, hm, "huge")
    sw = _tab_sum(d, sec, "large") if sec else 0
    x0 = cx - (tw + sw) // 2
    # HH:MM and seconds on one baseline: HH:MM scaled twice (baseline 2 * BASE72 below the
    # upper edge), seconds once and SEC_DY lower -> HH:MM down by SEC_DY - BASE72
    hm_y = time_y + SEC_DY - BASE72
    if hm != _TIME["hm"] or bool(sec) != bool(_TIME["sec"]):
        old = _TIME["hm"]
        if old is None or len(old) != len(hm) or bool(sec) != bool(_TIME["sec"]):
            if old is not None:
                d.clear_rect(lx + 16, time_y, lw - 32, 150, LEFT_BG)
            _draw_tabular(d, hm, x0 + tw // 2, hm_y, disp.FG, "huge", bg=LEFT_BG)
            yield
        else:
            # only the changed digits (fixed boxes -> same positions)
            ws = _tab_widths(d, hm, "huge")
            x = x0
            for i, ch in enumerate(hm):
                if ch != old[i]:
                    _draw_tabular(d, ch, x + ws[i] // 2, hm_y, disp.FG, "huge", bg=LEFT_BG)
                    yield
                x += ws[i]
        _TIME["hm"] = hm
        _TIME["sec"] = None
    if sec and sec != _TIME["sec"]:
        _draw_tabular(d, sec, x0 + tw + sw // 2, time_y + SEC_DY, disp.FG_DIM, "large", bg=LEFT_BG)
        _TIME["sec"] = sec
    _TIME["sec"] = sec
    yield
    if full or (hour == 0 and minute == 0 and second < 2):
        dy = time_y + 168
        d.clear_rect(lx + 16, dy, lw - 32, y1 - dy - 8, LEFT_BG)
        if ampm:
            d.text_centered(ampm, cx, dy - 12, disp.FG_DIM, size="small", bg=LEFT_BG)
            dy += 20
        d.text_centered("{}, {:02d}.{:02d}.{:04d}".format(WEEKDAYS[weekday % 7], mday, month, year), cx, dy,
                        disp.FG_DIM, size="medium", bg=LEFT_BG)
        if not ntp_clock.is_synced():
            d.text_centered("Time not set - open the web UI or use NTP", cx, dy + 60, disp.ALERT_RED,
                            size="small", bg=LEFT_BG)
        elif dst:
            d.text_centered("Daylight Saving Time", cx, dy + 60, disp.ACCENT, size="small", bg=LEFT_BG)
        yield
    yield from app_screens.clock_cards(d, cfg, full)


def _clock_full(d, cfg, full):
    cx = W // 2
    general = cfg.get("general") or {}
    clk = (cfg.get("widgets") or {}).get("clock") or {}
    if full and logo_mod is not None and clk.get("show_logo", True):
        # info_cached(): logo.info() (os.stat + open) is expensive -- read again only on changes
        inf = logo_mod.info_cached()
        if inf:
            k = min(1.0, (W - 40) / inf["w"])
            x, y = logo_mod.position(inf, W)
            if k < 1:
                x = 20
            yield from logo_mod.blend_steps(inf, disp.themed(disp.BLACK))
            logo_mod.draw(d.target, x, y + CLOCK_DY, clk.get("logo_mode", "auto"), inf, bg=disp.themed(disp.BLACK), scale=k)
        yield
    lt, dst = ntp_clock.local_time(cfg)
    year, month, mday, hour, minute, second, weekday = lt[:7]
    ampm = ""
    hh = hour
    if not general.get("hour24", True):
        ampm = "AM" if hour < 12 else "PM"
        hh = hour % 12 or 12
    if general.get("show_seconds", True):
        ts = "{:02d}:{:02d}:{:02d}".format(hh, minute, second)
    else:
        ts = "{:02d}:{:02d}".format(hh, minute)
    time_y, date_y = CLOCK["time_y"] + CLOCK_DY, CLOCK["date_y"] + CLOCK_DY
    _draw_tabular(d, ts, cx, time_y, disp.FG, CLOCK["time_px"])
    if ampm:
        d.text(ampm, W - (90 if PORTRAIT else 200), time_y + (-50 if PORTRAIT else 20), disp.FG_DIM, size="medium", bg=disp.BLACK)
    yield
    ds = "{}, {:02d}.{:02d}.{:04d}".format(WEEKDAYS[weekday % 7], mday, month, year)
    if full or (hour, minute, second) < (0, 0, 2):
        d.clear_rect(0, date_y, W, 110)
        d.text_centered(ds, cx, date_y, disp.FG_DIM, size="medium", bg=disp.BLACK)
        if not ntp_clock.is_synced():
            d.text_centered("Time not set - open the web UI or use NTP", cx, date_y + 64,
                            disp.ALERT_RED, size="small", bg=disp.BLACK)
        elif dst:
            d.text_centered("Daylight Saving Time", cx, date_y + 64, disp.ACCENT, size="small",
                            bg=disp.BLACK)


# ---------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------
def _scheme():
    try:
        import webserver
        return "https" if webserver.HTTPS.get("active") else "http"
    except Exception:
        return "http"


# ---------------------------------------------------------------------
# Device
# ---------------------------------------------------------------------
def _uptime_txt(s):
    if s < 3600:
        return "{} min".format(s // 60)
    if s < 172800:
        return "{:.1f} h".format(s / 3600.0)
    return "{} days".format(s // 86400)


def _system(d, cfg, full):
    """Three tiles: network, device, address of the web interface with the button for the WiFi."""
    net = live_state.STATE.get("net") or {}
    if full:
        for (x, y, w, h), title, right in zip(SYS_BOX, ("NETWORK", "DEVICE", "WEB UI"), ("", "v" + app_info.fw_version(), "")):
            yield from app_screens._tile(d, x, y, w, h)
            d.text(title, x + 20, y + 12, disp.ACCENT, size="small", bg=gfx.CARD)
            if right:
                d.text_right(right, x + w - 20, y + 12, disp.FG_DIM, size="small", bg=gfx.CARD)
            yield
        x, y, w, h = WIFI_BTN
        d.round_rect(x, y, x + w, y + h, 12, gfx.CARD_LINE)
        d.text_middle("WiFi", x + w // 2, y + h // 2, disp.FG, size="small")
        yield
    L = gfx.LINE

    def kv(k, label, value, color=None):
        """Row k of the network tile, from 10 on of the device tile"""
        x, y, w, _h = SYS_BOX[k // 10]
        gfx.kv(d, x + 20, y + 52 + k % 10 * L, label, value, w - 40, color, bg=gfx.CARD)

    li = eth.info()
    lan = li.get("ip")
    kv(0, "LAN", lan or (li.get("msg") or "-"), disp.UP if lan else disp.AMBER)
    kv(1, "Netmask", li.get("netmask") or "-")
    yield
    kv(2, "Gateway", li.get("gateway") or "-")
    kv(3, "DNS", li.get("dns") or "-")
    yield
    kv(4, "Address", "static" if li.get("static") else "DHCP")
    yield
    mode = net.get("mode")
    if mode == "sta":
        wifi, col = "{} ({})".format(net.get("ip") or "-", net.get("ssid") or ""), None
    elif mode == "ap":
        wifi = "AP {} ({})".format(net.get("ip") or "-", net.get("ssid") or "")
        col = disp.AMBER if net.get("fallback") else None
    else:
        wifi, col = "off", disp.FG_DIM
    kv(5, "WiFi", _fit(d, wifi, "small", SYS_BOX[0][2] - 130), col)
    yield
    sch = _scheme()
    kv(6, "HTTPS", "on" if sch == "https" else "off", disp.UP if sch == "https" else disp.AMBER)
    src = ntp_clock.source() or "not set"
    kv(7, "Clock", "{}{}".format(src, " (NTP ok)" if ntp_clock.ntp_ok() else ""),
       disp.UP if ntp_clock.ntp_ok() else (disp.FG if ntp_clock.is_synced() else disp.ALERT_RED))
    yield
    kv(8, "NTP server", _fit(d, ntp_clock.server(cfg), "small", SYS_BOX[0][2] - 200))
    yield
    kv(10, "Firmware", _fit(d, hal.firmware_name().replace(" with ESP32P4", ""), "small", SYS_BOX[1][2] - 180))
    yield
    kv(11, "Host name", hal.hostname())
    yield
    kv(12, "Network sockets", "56 (own firmware)" if hal.IS_BMS_FW else "10 (UIFlow2)", None if hal.IS_BMS_FW else disp.AMBER)
    yield
    kv(13, "Running for", _uptime_txt(live_state.uptime_s()))
    yield
    mf = hal.mem_free()
    kv(14, "Free RAM", "{} KB".format(mf // 1024) if mf is not None else "-")
    yield
    try:
        p = perf.summary()
        kv(15, "Loop lag avg / max", "{:.1f} / {} ms".format(p["lag_avg_ms"], p["lag_max_ms"]), disp.AMBER if p["lag_max_ms"] > 200 else None)
    except Exception:
        pass
    yield
    pct, volt = hal.battery()
    kv(16, "Battery", "{} % ({:.2f} V)".format(pct, volt) if pct is not None and volt else "-")
    yield
    pw = auth.initial_password()
    if pw:
        kv(17, "Login (initial)", "{} / {}".format(auth.user(), pw), disp.AMBER)
    else:
        kv(17, "Login", auth.user())
    yield
    usb = usb_keyboard.STATE
    kv(18, "USB keyboard", usb["text"], disp.UP if usb["device"] else disp.FG_DIM)
    yield
    if full:
        ip = lan or net.get("ip")
        url = "{}://{}".format(sch, ip) if ip else "-"
        x, y, w, h = SYS_BOX[2]
        room = w - 40 if PORTRAIT else w - 300
        d.text(url, x + 20, y + 52, disp.FG, size=d.fit_size(url, "medium", room), bg=gfx.CARD)


# ---------------------------------------------------------------------
REDRAW = [False]        # True: the application wants the current page to be drawn completely again (main.py)
REFRESH_AT = [None]     # time (ticks_ms) for a partial redraw (e.g. button back to normal)


def draw_gen(d, name, cfg, full=True):
    """Draw the content of a page in pieces: yield after every piece (a 24 px text ~2 ms,
    40 px ~3 ms). full=True: clear the area first (change of the page), False: refresh values."""
    try:
        if full:
            sh = CONTENT_H // CLEAR_STRIPS + 1
            for i in range(CLEAR_STRIPS):
                d.clear_rect(0, TOP + i * sh, W, min(sh, NAV_Y - TOP - i * sh))
                yield
        if name == "clock":
            g = _clock(d, cfg, full)
        elif name == "system":
            g = wifi_page.draw(d, full) if wifi_page.is_open() else _system(d, cfg, full)
        elif name == display_lock.PAGE:
            g = display_lock.draw(d, full)
        else:
            g = app_screens.draw(d, name, cfg, full)
        if g is not None:
            for _ in g:
                yield
    except Exception as e:
        if getattr(d, "raise_errors", False):
            raise
        d.clear_rect(0, TOP, W, CONTENT_H)
        d.text("Screen error ({})".format(name), 40, TOP + 30, disp.ALERT_RED, size="small")
        d.text(str(e)[:80], 40, TOP + 80, disp.FG_DIM, size="small")
        print("screen", name, repr(e))
    d.show()


def draw_screen(d, name, cfg, full=True):
    """Draw a page in one go (tests, PC)."""
    for _ in draw_gen(d, name, cfg, full):
        pass


def draw_all(d, name, cfg):
    """Status bar, content and navigation in one go (tests, pictures on the PC)."""
    status_bar(d, cfg, name, force=True)
    draw_screen(d, name, cfg)
    nav_bar(d, name)


def key(name, k, cfg):
    """Key of a USB keyboard (usb_keyboard.py). F1, F2 ... change the page; same answers as touch()."""
    try:
        if len(k) > 1 and k[0] == "F":
            lst = active_screens()
            n = int(k[1:]) - 1
            return ("goto", lst[n]) if n < len(lst) else False
        if name == display_lock.PAGE:
            return _released(display_lock.key(k))
        if name == "clock" or name in SYSTEM_TAIL:
            return wifi_page.key(k) if name == "system" and wifi_page.is_open() else False
        return app_screens.key(name, k)
    except Exception as e:
        print("key", name, repr(e))
        return False


def touch(name, x, y, cfg):
    """Touch in the content of a page. True = handled (draw values again), "full" = draw the page
    again, ("goto", page) = change to another page, False = nothing."""
    try:
        if name in SYSTEM_TAIL:
            if wifi_page.is_open():
                return wifi_page.touch(x, y)
            return wifi_page.show() if gfx.hit(WIFI_BTN, x, y, 6) else False
        if name == display_lock.PAGE:
            return _released(display_lock.touch(x, y))
        if name == "clock":
            split = ((cfg.get("widgets") or {}).get("clock") or {}).get("split", True)
            return app_screens.touch_clock(x, y, display_lock.locked(cfg)) if split else False
        r = app_screens.touch(name, x, y, cfg)
        return r if r == "full" or isinstance(r, tuple) else bool(r)
    except Exception as e:
        print("touch", name, repr(e))
        return False


_arrange(False)               # app_screens does it for itself
