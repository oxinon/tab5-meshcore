"""
Entry point of Tab5 MeshCore -- system part.

M5Stack Tab5 (ESP32-P4), tab5-firmware or UIFlow2, optionally LAN Module PoE (W5500). Procedure:
  1. Load settings, display (landscape or upright, posture.py) with colour scheme, boot log
  2. Clock from the RTC, LAN (eth.py), WiFi (wifi_manager.py: off, AP or station), NTP
  3. Create the application (app.setup), web server (HTTP + HTTPS), tasks of the application (app.tasks)
  4. Background: net_task (LAN/WiFi, late LAN address, NTP every hour), gc_task, perf.run,
     touch_task (asks for touches every 20 ms)
  5. Display loop: status bar, pages, navigation at the bottom, refreshing the values

Operation (no buttons): navigation at the bottom = choose a page ("Clock" = start page + automatic change),
touches in the content = buttons of the application (app_screens.touch).

Rule: one asyncio loop, nothing blocks longer than ~20 ms in one go.
"""

# mount /flash again with a large LittleFS lookahead -- before every file access (see fsmount.py)
import fsmount
try:
    fsmount.tune()
except Exception as _e:
    fsmount.INFO["err"] = repr(_e)
print("flash: lookahead", "tuned" if fsmount.INFO["tuned"] else "default", fsmount.INFO["err"] or "")

import os
import time
import gc
import uasyncio as asyncio
import M5

import config_store
import hal
import eth
import wifi_manager
import display as disp
import display_lock
import ntp_clock
import webserver
import levels
import live_state
import logo as logo_mod
import perf
import lan_guard
import diag
import posture
import screens
import usb_keyboard
import app
import app_info


# ---------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------
_BOOT_LOG_LINE_H = 40
_BOOT_LOG_TOP = 100
_BOOT_LOG_MAX_LINES = 14


def _boot_log(d, lines, msg, color=None):
    """One line into the boot log. Draws only the new line; if there is no room, builds the picture again."""
    lines.append((msg, color or disp.FG))
    print(msg)
    if len(lines) == 1 or len(lines) > _BOOT_LOG_MAX_LINES:
        del lines[:-1]
        d.clear(disp.BLACK)
        d.text_centered(app_info.TITLE, d.WIDTH // 2, 24, disp.ACCENT, size="medium")
        d.hline(200, 80, d.WIDTH - 400, disp.ACCENT_DIM)
    y = _BOOT_LOG_TOP + (len(lines) - 1) * _BOOT_LOG_LINE_H
    m, c = lines[-1]
    d.text(m, 60, y, c, size=d.fit_size(m, "small", d.WIDTH - 120))


def _scheme(cfg):
    """https if switched on and a certificate is in /flash/tls."""
    if not (cfg.get("web") or {}).get("https", True):
        return "http"
    try:
        os.stat(config_store.path("tls/cert.der"))
        return "https"
    except OSError:
        return "http"


def _boot_login(d, lines):
    """Show the initial password as long as it has not been changed (only visible on the device)."""
    try:
        import auth
        pw = auth.initial_password()
        if pw:
            _boot_log(d, lines, "Login: {} / {}".format(auth.user(), pw), disp.AMBER)
            live_state.STATE["login_hint"] = True
    except Exception as e:
        print("auth:", repr(e))


def boot_diagnostics(d, cfg):
    """Boot log: time, LAN, WiFi, address of the web interface."""
    lines = []
    _boot_log(d, lines, "Booting {} v{} ({})...".format(app_info.NAME, app_info.fw_version(), hal.BOARD))
    for txt, col in app.boot_lines(cfg):
        _boot_log(d, lines, txt, col)

    if ntp_clock.check_rtc_at_boot():
        _boot_log(d, lines, "Clock: taken from RTC", disp.UP)
    else:
        _boot_log(d, lines, "Clock: not set yet", disp.AMBER)

    lan = {"ip": None}
    if (cfg.get("lan") or {}).get("enabled", True):
        lan = eth.start(cfg, log=lambda m: _boot_log(d, lines, m))
        if lan.get("ip"):
            _boot_log(d, lines, "LAN: {}{}".format(lan["ip"], " (static)" if lan.get("static") else ""), disp.UP)
            if ntp_clock.sync(retries=2):
                _boot_log(d, lines, "NTP via LAN: time synced", disp.UP)
        else:
            _boot_log(d, lines, "LAN: {}".format(lan.get("msg")), disp.AMBER)

    mode = cfg.get("wifi", {}).get("mode", "ap")
    _boot_log(d, lines, "WiFi mode: {}".format({"sta": "Station", "off": "off (LAN only)"}.get(mode, "Access point")))
    net = wifi_manager.setup(cfg, ntp_clock.sync, log=lambda m: _boot_log(d, lines, m), lan_ip=lan.get("ip"))
    if net.get("ntp"):
        _boot_log(d, lines, "NTP: time synced", disp.UP)

    if lan.get("ip"):
        _boot_log(d, lines, "Web UI: {}://{}".format(_scheme(cfg), lan["ip"]), disp.UP)
        if net["mode"] == "sta":
            # WiFi has an address of its own -> show it too
            _boot_log(d, lines, "WiFi {}: {}".format(net["ssid"], net["ip"]), disp.UP)
        _boot_login(d, lines)
    elif net["mode"] == "sta":
        _boot_log(d, lines, "WiFi connected: {}".format(net["ssid"]), disp.UP)
        _boot_log(d, lines, "Web UI: {}://{}".format(_scheme(cfg), net["ip"]), disp.UP)
        _boot_login(d, lines)
    else:
        ap_cfg = cfg.get("ap", {})
        if net.get("fallback"):
            _boot_log(d, lines, "Fallback: access point for setup", disp.ALERT_RED)
        _boot_log(d, lines, "AP SSID: {}".format(ap_cfg.get("ssid", "?")), disp.AMBER)
        _boot_log(d, lines, "AP password: {}".format(ap_cfg.get("password") or "(open)"), disp.AMBER)
        _boot_log(d, lines, "Web UI: {}://{}".format(_scheme(cfg), net["ip"]), disp.AMBER)
        _boot_login(d, lines)
    live_state.STATE["net"] = {"mode": net["mode"], "ip": net["ip"], "ssid": net["ssid"],
                               "fallback": net.get("fallback", False), "lan_ip": lan.get("ip"),
                               "sta_ok": net["mode"] == "sta" and bool(net["ip"])}
    time.sleep(20 if live_state.STATE.pop("login_hint", False) else 4)
    return net


# ---------------------------------------------------------------------
# Hintergrund
# ---------------------------------------------------------------------
def _lan_late(net):
    """LAN got its address only after the start (DHCP slower than lan.timeout_s; 6-31 s on the
    W5500 depending on the switch). If only the emergency access point is on and nobody is connected to it,
    it is switched off; the web interface is then available at the LAN address."""
    if net.get("mode") != "ap" or not net.get("fallback"):
        return
    if wifi_manager.station_count():
        return                                  # somebody is just setting things up through the access point
    wifi_manager.stop_ap()
    net.update(mode="lan", ip=eth.ip(), ssid=None, fallback=False)
    print("LAN up after boot - fallback access point off")


async def net_task(cfg):
    """Watch LAN/WiFi (every 5 s without a LAN address, otherwise every 30 s) and set the time
    by NTP every hour. NTP runs without blocking (ntp_clock.sync_async with an own
    DNS request); after failures it is tried less often (1, 2, 4 ... at most 15 min)."""
    next_ntp = time.ticks_add(time.ticks_ms(), 3600 * 1000 if ntp_clock.ntp_ok() else 0)
    fails = 0
    lan_on = (cfg.get("lan") or {}).get("enabled", True) and eth.present()   # without module at the start: WiFi only
    while True:
        await asyncio.sleep(5 if lan_on and not eth.ip() else 30)
        perf.begin("net_task")
        net = live_state.STATE["net"]
        lan_ok = False
        if lan_on:
            had = net.get("lan_ip")
            lan_ok = eth.check()
            net["lan_ip"] = eth.ip()
            if had and not lan_ok:                           # failure in the log (USB console)
                net["lan_lost"] = net.get("lan_lost", 0) + 1
                print("LAN lost:", eth.brief(), eth.info().get("msg"))
            if lan_ok and not had:
                print("LAN: {} ({})".format(eth.ip(), "back" if net.get("lan_lost") else "after boot"))
                next_ntp = time.ticks_ms() if not ntp_clock.ntp_ok() else next_ntp
            if lan_ok:
                _lan_late(net)
        if wifi_manager.BUSY[0]:                             # the display is searching or connecting
            continue
        if net.get("mode") == "sta":
            net["sta_ok"] = wifi_manager.sta_connected()      # status bar: WiFi green/yellow
            if not net["sta_ok"]:
                print("WiFi lost - reconnecting")
                wifi_manager.sta_reconnect(cfg)
                continue
            ip = wifi_manager.sta_ip()
            if ip and ip != net.get("ip"):
                net["ip"] = ip
        elif not lan_ok:
            continue
        ntp_clock.DNS["server"] = eth.info().get("dns") if lan_ok else wifi_manager.net_info("sta").get("dns")
        if time.ticks_diff(time.ticks_ms(), next_ntp) >= 0:
            if await ntp_clock.sync_async(ntp_clock.DNS["server"]):
                fails = 0
                wait_s = 3600
            else:
                fails += 1
                wait_s = min(60 << min(fails - 1, 4), 900)
            next_ntp = time.ticks_add(time.ticks_ms(), wait_s * 1000)


USB_HB_S = 30    # seconds between two heartbeat lines on the USB port


async def usb_heartbeat():
    """Every USB_HB_S a short line to the USB console: "hb <running time s> <free heap>".
    Without traffic the USB port of the Tab5 goes silent after 2-7 min (measured: silent without
    output, still responding after 15-16 min with a heartbeat every 10 s).
    In an endurance test the lines also show when the Tab5 has restarted."""
    since = 0
    while True:
        await hal.sleep_ms(USB_HB_S * 1000)
        up = hal.ticks_ms() // 1000
        line = perf.hb_line(up, gc.mem_free(), eth.brief(), since)
        print(line)
        diag.note(line)          # also into the ring buffer of the firmware (survives a restart)
        since = up


async def gc_task():
    """Memory: adjust the threshold of the automatic collection (a quarter of the free heap).
    gc.mem_free()/mem_alloc() take ~12 ms each (Tab5, walks through the heap) -> only every 30 s.
    Set it right at the start: until then the default of the firmware (56 KB) counted -> in the first 30 s
    many collections of ~50 ms each in the middle of drawing steps."""
    total = gc.mem_free() + gc.mem_alloc()
    while True:
        perf.begin("gc_task")
        live_state.uptime_s()
        free = gc.mem_free()
        if free < 768 * 1024:
            gc.collect()
            free = gc.mem_free()
        try:
            gc.threshold(free // 4 + total - free)
        except Exception:
            pass
        await asyncio.sleep(30)


# ---------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------
SLICE_MS = 12          # Drawing: at most this long in one go (plus one call)
REFRESH_MS = 2000       # refresh the values of the page (without clearing)
TOUCH_POLL_MS = 20      # ask for touches (at 100 ms short taps got lost)
TAPS = []               # (x, y) of new touches, collected by touch_task


async def touch_task():
    """Ask for touches every 20 ms (M5.update + getCount ~16 us). A new tap is remembered;
    a running redraw is then interrupted (display_task.show)."""
    prev = False
    while True:
        await asyncio.sleep_ms(TOUCH_POLL_MS)
        try:
            M5.update()
            touching = M5.Touch.getCount() > 0
            if touching and not prev and len(TAPS) < 4:
                TAPS.append((M5.Touch.getX(), M5.Touch.getY()))
            prev = touching
        except Exception as e:
            print("touch:", repr(e))
            await asyncio.sleep(1)


async def display_task(d, cfg):
    manual = False
    cut = False            # a refresh was interrupted in the middle: parts may be half drawn

    def start_name():
        lst = screens.active_screens()
        want = cfg.get("general", {}).get("start_screen", "clock")
        return want if want in lst else lst[0]

    name = "clock" if display_lock.locked(cfg) else start_name()

    async def show(new_name=None, full=True):
        """Change the page (new_name) or refresh its values (full=False). In pieces; a new tap
        interrupts a refresh (the tap is handled right after)."""
        nonlocal name, cut
        full = full or cut
        cut = False
        lst = screens.active_screens()
        if new_name is not None:
            name = new_name
        if name not in lst and name != display_lock.PAGE:
            name = lst[0]
        if full:
            screens.status_bar(d, cfg, name, force=True)
            screens.nav_bar(d, name)
        # Combine pieces: hand over the loop only when SLICE_MS have passed since the last time
        # (some pages hand over after every drawing call; a text takes 2-4 ms on the device).
        perf.begin(name)
        t = ts = time.ticks_ms()
        for i, _ in enumerate(screens.draw_gen(d, name, cfg, full)):
            now = time.ticks_ms()
            perf.draw_step(name, i, time.ticks_diff(now, ts), full)
            ts = now
            el = time.ticks_diff(now, t)
            if el < SLICE_MS:
                continue
            perf.draw(name, el)
            if TAPS and not full:
                # Pages that know what is already on the screen simply go on next time (typing on the keyboard)
                cut = not screens.resumable(name)
                if not cut:                         # also if the tap hits nothing: the rest is drawn at once, not at the next refresh
                    screens.REFRESH_AT[0] = now
                return
            await asyncio.sleep_ms(0)
            t = ts = time.ticks_ms()
        perf.draw(name, time.ticks_diff(time.ticks_ms(), t))

    async def go(target):
        """Change to a page; while the display is locked the keypad comes first."""
        page = display_lock.gate(target, cfg)
        if page != display_lock.PAGE:
            screens.on_nav(page)
        await show(page)

    locked = display_lock.locked(cfg)
    display_lock.used()
    levels.apply(cfg)
    last_pos = time.ticks_ms()
    d.clear(disp.BLACK)
    await show(name)
    now = time.ticks_ms()
    last_switch = last_draw = last_bar = now
    seen_logo = logo_mod.VERSION

    while True:
        await asyncio.sleep_ms(50)
        now = time.ticks_ms()

        dc = cfg.get("display", {})
        if disp.set_theme(dc.get("theme")):
            d.clear(disp.BLACK)
            await show()
            last_draw = now

        if d.auto and time.ticks_diff(now, last_pos) >= posture.POLL_MS:
            last_pos = now
            upright = posture.poll()
            if upright is not None and upright != d.portrait:
                TAPS.clear()                    # they belong to the old picture
                screens.turn(d, upright)
                await show()
                last_draw = time.ticks_ms()
                continue

        # Before the touches: what was tapped after the time has passed does not count any more
        was, locked = locked, display_lock.check(cfg)
        if (locked and not was) or (name == display_lock.PAGE and (not locked or display_lock.idle_ms() >= display_lock.PAD_IDLE_MS)):
            TAPS.clear()
            usb_keyboard.KEYS.clear()
            manual = False
            await go("clock")
            last_switch = last_draw = time.ticks_ms()
            continue
        if was and not locked and name == "clock":      # switched off in the browser: the messages may be shown again
            await show()
            last_draw = now
            continue

        if usb_keyboard.KEYS or TAPS:
            display_lock.used()
            if levels.dark():                           # nobody could see what was touched: only switch it on
                TAPS.clear()
                usb_keyboard.KEYS.clear()
        levels.apply(cfg)

        if usb_keyboard.KEYS:
            # All waiting keys at once, then draw: fast typing must not wait for the display
            r = False
            while usb_keyboard.KEYS and not isinstance(r, tuple):
                k = screens.key(name, usb_keyboard.KEYS.pop(0), cfg)
                r = k if k == "full" or isinstance(k, tuple) else r or bool(k)
            if r:
                manual = True
                if isinstance(r, tuple):
                    await go(r[1])
                else:
                    await show(full=(r == "full"))
                last_switch = last_draw = time.ticks_ms()
            continue

        if TAPS:
            x, y = TAPS.pop(0)
            target = screens.nav_hit(x, y)
            if target is not None:
                manual = target != "clock"
                await go(target)
                last_switch = last_draw = now
                continue
            r = screens.touch(name, x, y, cfg)
            if r:
                manual = True
                if isinstance(r, tuple):
                    await go(r[1])
                else:
                    await show(full=(r == "full"))
                last_switch = last_draw = now
            elif cut:
                await show()
                last_draw = now
            continue

        ra = screens.REFRESH_AT[0]
        if ra is not None and time.ticks_diff(now, ra) >= 0:
            screens.REFRESH_AT[0] = None
            await show(full=False)
            last_draw = now
            continue

        if screens.REDRAW[0]:
            screens.REDRAW[0] = False
            await show()
            last_draw = now
            continue

        if time.ticks_diff(now, last_bar) >= 1000:
            perf.begin("status_bar")
            screens.status_bar(d, cfg, name)
            last_bar = now

        cyc = int(cfg.get("general", {}).get("cycle_seconds", 0) or 0)
        if cyc and not manual and not locked and time.ticks_diff(now, last_switch) >= max(3, cyc) * 1000:
            lst = screens.cycle_screens()
            await show(lst[(lst.index(name) + 1) % len(lst)] if name in lst else lst[0])
            last_switch = last_draw = now
            continue

        if logo_mod.VERSION != seen_logo:
            seen_logo = logo_mod.VERSION
            if name == "clock":
                await show()
                last_draw = now
            continue
        # Clock with seconds: every second, otherwise every REFRESH_MS -- only values, without clearing
        if time.ticks_diff(now, last_draw) >= (1000 if screens.shows_seconds(name, cfg) else REFRESH_MS):
            await show(full=False)
            last_draw = now


# ---------------------------------------------------------------------
async def main():
    cfg = config_store.load_config()
    disp.set_theme(cfg.get("display", {}).get("theme"))
    d = disp.Display(rotation=cfg.get("display", {}).get("rotation", "auto"))
    if d.auto and posture.at_boot(time.sleep_ms):
        d.turn(True)
    screens.arrange(d.portrait)
    ntp_clock.configure(cfg)
    boot_diagnostics(d, cfg)
    t = time.ticks_ms()
    logo_mod.prepare_at_boot(disp.themed(disp.BLACK))      # clock page: logo ready in the colour scheme
    print("logo: prepared in {} ms".format(time.ticks_diff(time.ticks_ms(), t)))
    gc.collect()
    try:
        gc.threshold(4 * 1024 * 1024)       # at once; gc_task adjusts it every 30 s afterwards
    except Exception:
        pass

    def save_now():
        app.to_config(cfg)
        config_store.save_config(cfg)

    app.setup(cfg, save_now)
    webserver.CFG = cfg
    webserver.save_now = save_now
    asyncio.create_task(webserver.start())
    for coro in app.tasks(cfg):
        asyncio.create_task(coro)
    asyncio.create_task(perf.run())
    asyncio.create_task(net_task(cfg))
    asyncio.create_task(gc_task())
    asyncio.create_task(touch_task())
    asyncio.create_task(usb_heartbeat())
    asyncio.create_task(lan_guard.run(lambda: webserver.CFG or cfg))          # LAN hangs -> W5500 again, otherwise restart
    diag.boot(lan_guard.log)        # reset reason, who called esp_restart, core dump (firmware bms4 and later)
    lan_guard.boot_note()
    if lan_guard.watchdog_start(cfg):
        perf.FEED[0] = lan_guard.feed
    live_state.STATE["booting"] = False
    await display_task(d, cfg)


try:
    asyncio.run(main())
except KeyboardInterrupt:
    lan_guard.watchdog_relax()                 # Ctrl+C for installing: the watchdog must not trigger
    hal.before_reset()
    print("stopped (Ctrl-C)")
except Exception as e:
    lan_guard.watchdog_relax()
    hal.before_reset()
    import sys
    print("=" * 40)
    print("main() aborted with an error:")
    sys.print_exception(e)
    print("=" * 40)
    print("After debugging: import machine; machine.reset()")
