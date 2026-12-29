"""WiFi with three modes (web interface: "System"), in addition to LAN (eth.py):

  "ap"  (access point)
        The device opens its own WiFi (DHCP: 192.168.4.2, .3, ...). Optionally the home WiFi
        is connected for a MOMENT before, only to get the time by NTP, and disconnected BEFORE
        the access point starts -- a client mode that stays active would tie the channel of the
        access point to the router.

  "sta" (station)
        The device joins the home WiFi. The web interface is then available at the IP address
        the router assigns (shown on the display while booting). If the connection fails at the
        start, the device still opens its access point as emergency access, so that the
        settings can be corrected.
        Optionally with a static IP address (wifi.static: IP, mask, gateway, DNS)
        instead of DHCP -- then the web interface always has the same address.

  "off" LAN only.
"""

try:
    import network
except ImportError:          # PC tests: only the pure helper functions (valid_ip, static_tuple)
    network = None
import asyncio
import time

import app_info
import live_state

try:
    import _thread
except ImportError:
    _thread = None


BUSY = [False]           # a search or a change of the network is running: net_task must not interfere
SCAN_S = 20
JOIN_S = 20

_static_active = False   # is the station running with a static IP address?


def valid_ip(s):
    """True for an IPv4 address of the form a.b.c.d (0..255 each)."""
    try:
        parts = str(s).strip().split(".")
        if len(parts) != 4:
            return False
        for p in parts:
            if not p.isdigit() or int(p) > 255:
                return False
        return True
    except Exception:
        return False


def static_tuple(st):
    """wifi.static -> (ip, mask, gateway, dns) for WLAN.ifconfig(), or
    None if the details are incomplete/invalid. DNS empty = gateway."""
    if not isinstance(st, dict):
        return None
    ip = str(st.get("ip") or "").strip()
    mask = str(st.get("netmask") or "").strip() or "255.255.255.0"
    gw = str(st.get("gateway") or "").strip()
    dns = str(st.get("dns") or "").strip() or gw
    for v in (ip, mask, gw, dns):
        if not valid_ip(v):
            return None
    return (ip, mask, gw, dns)


def _no_power_save(sta):
    """WiFi power saving off: with the default mode of the firmware (PM_PERFORMANCE) the radio sleeps
    between the beacons; answers and ping varied between 2 and ~150 ms because of that
    (measured on a CoreS3). The device is connected to a power supply."""
    try:
        sta.config(pm=getattr(sta, "PM_NONE", 0))
    except Exception as e:
        print("WiFi power save not changed:", e)


def _connect_sta(ssid, password, timeout_s, static=None):
    global _static_active
    sta = network.WLAN(network.STA_IF)
    sta.active(True)
    _no_power_save(sta)
    _static_active = False
    if static:
        try:
            sta.ifconfig(static)
            _static_active = True
        except Exception as e:
            print("Static IP not applied ({}), using DHCP".format(e))
    if not sta.isconnected():
        try:
            sta.connect(ssid, password)
        except Exception as e:
            print("STA connect error:", e)
        t0 = time.time()
        while not sta.isconnected() and time.time() - t0 < timeout_s:
            time.sleep(0.3)
    return sta


def _sta_off():
    sta = network.WLAN(network.STA_IF)
    try:
        sta.disconnect()
    except Exception:
        pass
    try:
        sta.active(False)
    except Exception:
        pass


def start_ap(cfg):
    """Starts the access point, returns its own IP address (usually 192.168.4.1)."""
    ap_cfg = cfg.get("ap", {})
    ssid = ap_cfg.get("ssid") or app_info.AP_SSID
    password = ap_cfg.get("password") or ""
    channel = ap_cfg.get("channel", 6)

    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    kwargs = {"essid": ssid}
    if password and len(password) >= 8:
        kwargs["password"] = password
        kwargs["authmode"] = network.AUTH_WPA_WPA2_PSK
    else:
        kwargs["authmode"] = network.AUTH_OPEN
    try:
        ch = int(channel)
        if 1 <= ch <= 13:
            kwargs["channel"] = ch
    except (TypeError, ValueError):
        pass
    try:
        ap.config(**kwargs)
    except Exception as e:
        print("AP config error ({}), retrying without channel".format(e))
        kwargs.pop("channel", None)
        ap.config(**kwargs)

    t0 = time.time()
    while not ap.active() and time.time() - t0 < 5:
        time.sleep(0.2)
    return ap.ifconfig()[0]


def stop_ap():
    try:
        network.WLAN(network.AP_IF).active(False)
    except Exception:
        pass


def setup(cfg, ntp_sync_fn, log=print, lan_ip=None):
    """Sets up the WiFi according to wifi.mode ("ap", "sta" or "off" = LAN only).
    lan_ip: IP address of the LAN (eth.py) if the cable is already up -> then the time comes
    over the LAN, and "off" is allowed (otherwise emergency access point).
    -> dict {"mode": "ap"|"sta"|"lan", "ip", "ssid", "fallback": bool, "ntp": bool}"""
    w = cfg.get("wifi", {})
    mode = w.get("mode", "ap")
    ssid = (w.get("ssid") or "").strip()
    password = w.get("password", "")
    ntp_ok = False

    if mode == "off":
        if lan_ip:
            stop_ap()
            _sta_off()
            log("WiFi off - LAN only")
            return {"mode": "lan", "ip": lan_ip, "ssid": None, "fallback": False, "ntp": False}
        log("WiFi off, but no LAN - access point for setup")
        _sta_off()
        ip = start_ap(cfg)
        return {"mode": "ap", "ip": ip, "ssid": cfg.get("ap", {}).get("ssid"), "fallback": True, "ntp": False}

    if mode == "sta":
        stop_ap()
        if ssid:
            log("Connecting to WiFi '{}'...".format(ssid))
            static = None
            st_cfg = w.get("static") or {}
            if st_cfg.get("enabled"):
                static = static_tuple(st_cfg)
                if static:
                    log("Static IP {}".format(static[0]))
                else:
                    log("Static IP invalid - using DHCP")
            sta = _connect_sta(ssid, password, 20, static)
            if sta.isconnected():
                ntp_ok = bool(ntp_sync_fn())
                return {"mode": "sta", "ip": sta.ifconfig()[0], "ssid": ssid,
                        "fallback": False, "ntp": ntp_ok}
            log("WiFi '{}' not reachable".format(ssid))
        else:
            log("Station mode, but no WiFi configured")
        # emergency access: open the access point so that the web interface stays available
        _sta_off()
        ip = start_ap(cfg)
        return {"mode": "ap", "ip": ip, "ssid": cfg.get("ap", {}).get("ssid"),
                "fallback": True, "ntp": False}

    # --- AP-Modus ---
    if lan_ip:
        _sta_off()                       # the time comes over the LAN
    elif ssid and w.get("ntp_at_boot", True):
        log("NTP via WiFi '{}'...".format(ssid))
        try:
            sta = _connect_sta(ssid, password, 12)
            if sta.isconnected():
                ntp_ok = bool(ntp_sync_fn())
        except Exception as e:
            print("NTP uplink error:", e)
        _sta_off()
    else:
        _sta_off()
    ip = start_ap(cfg)
    return {"mode": "ap", "ip": ip, "ssid": cfg.get("ap", {}).get("ssid"),
            "fallback": False, "ntp": ntp_ok}


def sta_connected():
    try:
        return network.WLAN(network.STA_IF).isconnected()
    except Exception:
        return False


def sta_ip():
    try:
        return network.WLAN(network.STA_IF).ifconfig()[0]
    except Exception:
        return None


def net_info(mode):
    """Live network data of the active interface for the page "System":
    mask, gateway, DNS, MAC, in station mode also RSSI + static/DHCP."""
    out = {}
    try:
        sta = mode == "sta"
        wl = network.WLAN(network.STA_IF if sta else network.AP_IF)
        cfg = wl.ifconfig()
        out["netmask"], out["gateway"], out["dns"] = cfg[1], cfg[2], cfg[3]
        try:
            out["mac"] = ":".join("{:02X}".format(b) for b in wl.config("mac"))
        except Exception:
            pass
        if sta:
            out["static"] = _static_active
            try:
                out["rssi"] = wl.status("rssi")
            except Exception:
                pass
    except Exception:
        pass
    return out


def sta_reconnect(cfg):
    """Connect again in station mode after the connection was lost (does not
    block -- the caller checks sta_connected() later)."""
    w = cfg.get("wifi", {})
    ssid = (w.get("ssid") or "").strip()
    if not ssid:
        return
    sta = network.WLAN(network.STA_IF)
    try:
        sta.active(True)
        _no_power_save(sta)
        if not sta.isconnected():
            sta.connect(ssid, w.get("password", ""))
    except Exception as e:
        print("STA reconnect error:", e)


# ---- search and change of the network while running (display: wifi_page.py, web: /api/wifi-scan) ----
def _scan_job(sta, out):
    try:
        out.append(sta.scan())
    except Exception as e:
        out.append(e)


async def scan():
    """-> [(name, dBm, open?)], the strongest first; OSError with the reason. The search of the firmware blocks for some seconds: it runs
    in a thread, so that display, web server and watchdog go on."""
    if network is None:
        raise OSError("this device has no WiFi")
    if BUSY[0]:
        raise OSError("WiFi is busy, please try again")
    BUSY[0] = True
    sta, out, was_active = network.WLAN(network.STA_IF), [], True
    try:
        was_active = sta.active()
        sta.active(True)
        if was_active and not sta.isconnected():
            try:
                sta.disconnect()                # while it tries to connect, the chip refuses to search
            except Exception:
                pass
            await asyncio.sleep(0.2)
        try:
            _thread.stack_size(8192)
        except Exception:                       # CPython wants more
            pass
        try:
            _thread.start_new_thread(_scan_job, (sta, out))
        except Exception:                       # no threads, or no memory for one
            _scan_job(sta, out)
        t0 = live_state.ticks_ms()
        while not out:
            if live_state.ticks_diff(live_state.ticks_ms(), t0) > SCAN_S * 1000:
                was_active = True               # the thread still uses it
                raise OSError("no answer from the WiFi chip")
            await asyncio.sleep(0.05)
        if isinstance(out[0], Exception):
            raise OSError(str(out[0]) or "error")
        best = {}
        for n in out[0]:
            try:
                name = bytes(n[0]).decode()
            except (UnicodeError, ValueError):
                continue
            if name and (name not in best or n[3] > best[name][0]):
                best[name] = n[3], n[4] == 0
        return sorted([(k, v[0], v[1]) for k, v in best.items()], key=lambda x: -x[1])
    finally:
        BUSY[0] = False
        if not was_active:
            try:
                sta.active(False)
            except Exception:
                pass


def _dhcp(sta):
    global _static_active
    if _static_active:
        try:
            sta.ifconfig("dhcp")
        except Exception as e:
            print("WiFi: back to DHCP failed:", e)
        _static_active = False


async def join(cfg, ssid, password, save_now):
    """Connects to another network at once and saves it only if that works; otherwise back to the old one. -> (ok, text)"""
    global _static_active
    if network is None:
        return False, "this device has no WiFi"
    if BUSY[0]:
        return False, "WiFi is busy, please try again"
    BUSY[0] = True
    old = cfg.get("wifi") or {}
    sta = network.WLAN(network.STA_IF)
    was_active = sta.active()
    ok, why = False, "No connection"
    try:
        sta.active(True)
        _no_power_save(sta)
        try:
            sta.disconnect()
        except Exception:
            pass
        await asyncio.sleep(0.4)
        # a static address belongs to the network it was entered for
        static = dict(old.get("static") or {})
        if ssid != old.get("ssid"):
            static["enabled"] = False
        fixed = static_tuple(static) if static.get("enabled") else None
        if fixed:
            sta.ifconfig(fixed)
            _static_active = True
        else:
            _dhcp(sta)
        sta.connect(ssid, password)
        t0 = live_state.ticks_ms()
        while True:
            await asyncio.sleep(0.2)
            s = live_state.ticks_diff(live_state.ticks_ms(), t0) // 1000
            if sta.isconnected() and sta.ifconfig()[0] != "0.0.0.0":
                ok = True
                break
            st = sta.status()
            if s >= 4 and st == getattr(network, "STAT_WRONG_PASSWORD", -1):
                why = "Wrong password"
                break
            if s >= JOIN_S:
                why = "The network was not found" if st == getattr(network, "STAT_NO_AP_FOUND", -1) else "No connection: wrong password, or out of reach"
                break
        if ok:
            ip = sta.ifconfig()[0]
            cfg["wifi"] = dict(old, mode="sta", ssid=ssid, password=password, static=static)
            live_state.STATE["net"].update(mode="sta", ip=ip, ssid=ssid, sta_ok=True, fallback=False)
            stop_ap()
            try:
                save_now()
            except OSError as e:
                return False, "Connected, but it could not be saved ({})".format(e)
            return True, "Connected, address {}".format(ip)
    except Exception as e:                      # do not print the arguments: the password
        why = "WiFi error: {}".format(e)
    finally:
        if not ok:
            _back_to(cfg, sta, was_active)
        BUSY[0] = False
    return False, why


def _back_to(cfg, sta, was_active):
    """After a failed change: the old network again, as far as there was one."""
    global _static_active
    try:
        sta.disconnect()
    except Exception:
        pass
    w = cfg.get("wifi") or {}
    if live_state.STATE["net"].get("mode") == "sta" and w.get("ssid"):
        st = w.get("static") or {}
        fixed = static_tuple(st) if st.get("enabled") else None
        try:
            if fixed:
                sta.ifconfig(fixed)
                _static_active = True
            else:
                _dhcp(sta)
        except Exception as e:
            print("WiFi: static address:", e)
        sta_reconnect(cfg)
    elif not was_active:
        try:
            sta.active(False)
        except Exception:
            pass


def station_count():
    """Number of devices in the own access point, or None (access point off / the firmware
    does not tell)."""
    try:
        ap = network.WLAN(network.AP_IF)
        if not ap.active():
            return None
        return len(ap.status("stations"))
    except Exception:
        return None
