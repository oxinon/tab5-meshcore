"""
Wired network through the M5Stack LAN Module PoE (W5500, SPI) at the back on the M5-Bus of the Tab5.

  M5-Bus  module         Tab5
  7/9/11  MOSI/MISO/SCK  G18/G19/G5
  10      CS             G52
  22      RST            G48
  26      INT            G51
Checked on the device: LANModule(cs=52, rst=48, int=51), DHCP address after ~10 s.
The module is powered by PoE or by the 5 V of the M5-Bus (bus_power switches them on).

Driver: UIFlow2 has module.LANModule (cs, rst, int), which shares the SPI bus of the
display. If it is missing (older firmware), network.LAN with PHY_W5500 is tried.

Settings "lan" (web interface -> System):
  enabled, static {enabled, ip, netmask, gateway, dns}, cs, rst, int, timeout_s
State for /api/status: info()
"""

import time

import hal

_nic = None
_state = {"enabled": False, "present": False, "link": False, "ip": None, "netmask": None, "gateway": None,
          "dns": None, "mac": None, "static": False, "msg": "Switched off", "driver": None}

# Status codes of network.LAN (UIFlow2 docs): 3 = cable plugged in, 5 = has an IP address
ETH_CONNECTED = 3
ETH_DISCONNECTED = 4
ETH_GOT_IP = 5


def _pin(lc, name):
    try:
        return int(lc.get(name, hal.LAN_PINS[name]))
    except (TypeError, ValueError):
        return hal.LAN_PINS[name]


def _bus_power(lc, log):
    """Switch 5 V to the M5-Bus: the base powers the W5500 from 5 V. With USB only
    (no PoE / no DC jack at the base) the bus has no power otherwise."""
    if not lc.get("bus_power", True):
        return
    try:
        import M5
        M5.Power.setExtOutput(True)
        time.sleep_ms(300)                 # let the W5500 start
        log("LAN: 5V on M-Bus switched on")
    except Exception as e:
        print("LAN: setExtOutput:", e)


def _make(lc, log=print):
    cs, rst, intr = _pin(lc, "cs"), _pin(lc, "rst"), _pin(lc, "int")
    _bus_power(lc, log)
    try:
        from module import LANModule
    except ImportError:
        LANModule = None
    if LANModule is not None:
        _state["driver"] = "LANModule"
        tries = [(cs, rst, intr)]
        if intr < 0:
            tries.append((cs, rst, hal.LAN_INT_FALLBACK))   # some firmware wants an INT pin (M-Bus 26)
        errs = []
        for c, r, i in tries:
            nic = None
            try:
                nic = LANModule(cs=c, rst=r, int=i)
                nic.active(True)
                print("LAN: LANModule(cs={}, rst={}, int={}) ok".format(c, r, i))
                return nic
            except Exception as e:
                errs.append("cs={} rst={} int={}: {}".format(c, r, i, e))
                print("LAN: LANModule(cs={}, rst={}, int={}) failed: {!r}".format(c, r, i, e))
                if nic is not None:
                    try:
                        nic.deinit()
                    except Exception:
                        pass
        raise OSError("; ".join(errs))
    import network
    from machine import Pin, SPI
    if rst >= 0:                                   # reset the W5500 once
        p = Pin(rst, Pin.OUT, value=0)
        time.sleep_ms(20)
        p.value(1)
        time.sleep_ms(50)
    sp = hal.LAN_SPI
    spi = SPI(sp["id"], sck=Pin(sp["sck"]), mosi=Pin(sp["mosi"]), miso=Pin(sp["miso"]))
    kw = {"phy_type": network.PHY_W5500, "phy_addr": 0, "spi": spi, "cs": Pin(cs)}
    if intr >= 0:
        kw["int"] = Pin(intr)
    _state["driver"] = "network.LAN"
    return network.LAN(**kw)


def _static(lc):
    import wifi_manager
    st = lc.get("static") or {}
    return wifi_manager.static_tuple(st) if st.get("enabled") else None


def start(cfg, log=print):
    """Switch the W5500 on and wait for an IP address (at most timeout_s). -> info()"""
    global _nic
    lc = cfg.get("lan") or {}
    _state.update(enabled=bool(lc.get("enabled", True)), present=False, link=False, ip=None, static=False)
    if not _state["enabled"]:
        _state["msg"] = "Switched off"
        return info()
    try:
        if _nic is None:
            _nic = _make(lc, log)
        _nic.active(True)
        _state["present"] = True
        st = _static(lc)
        if st:
            try:
                _nic.ifconfig(st)
            except Exception:
                # LANModule of UIFlow2 wants the mask as prefix length (24 instead of 255.255.255.0)
                bits = sum(bin(int(x)).count("1") for x in st[1].split("."))
                _nic.ifconfig((st[0], bits, st[2], st[3]))
            _state["static"] = True
            log("LAN: static IP {}".format(st[0]))
        else:
            log("LAN: waiting for DHCP...")
        t0 = time.ticks_ms() if hasattr(time, "ticks_ms") else 0
        limit = max(2, int(lc.get("timeout_s", 20))) * 1000
        while True:
            _refresh()
            if _state["ip"]:
                break
            if not hasattr(time, "ticks_ms") or time.ticks_diff(time.ticks_ms(), t0) > limit:
                break
            time.sleep_ms(200)
        if _state["ip"]:
            try:
                _nic.set_default_netif()      # NTP and the services of the application use the cable
            except Exception:
                pass
            _state["msg"] = "OK"
        elif _state["link"]:
            _state["msg"] = "Cable connected, no IP (DHCP?)"
        else:
            _state["msg"] = "No cable / no link"
    except Exception as e:
        _state.update(present=False, msg="W5500 not found ({})".format(e))
        print("LAN:", repr(e))
    return info()


def _refresh():
    if _nic is None:
        return
    try:
        cfg = _nic.ifconfig()
        ip = cfg[0] if cfg and cfg[0] not in ("0.0.0.0", "") else None
        mask = cfg[1]
        if isinstance(mask, int):          # prefix length -> 255.255.255.0
            m = (0xFFFFFFFF << (32 - mask)) & 0xFFFFFFFF
            mask = ".".join(str((m >> s) & 255) for s in (24, 16, 8, 0))
        _state.update(ip=ip, netmask=mask, gateway=cfg[2], dns=cfg[3])
    except Exception:
        _state["ip"] = None
    try:
        s = _nic.status()
        _state["link"] = s in (ETH_CONNECTED, ETH_GOT_IP) or bool(_state["ip"])
    except Exception:
        try:
            _state["link"] = bool(_nic.isconnected())
        except Exception:
            _state["link"] = bool(_state["ip"])
    if _state["mac"] is None:
        try:
            _state["mac"] = ":".join("{:02X}".format(b) for b in _nic.config("mac"))
        except Exception:
            pass


def check():
    """Update the state (net_task, every 30 s). -> True if LAN has an IP address."""
    if _nic is None or not _state["enabled"]:
        return False
    was = _state["ip"]
    _refresh()
    if _state["ip"]:
        _state["msg"] = "OK"
        if not was:
            try:
                _nic.set_default_netif()
            except Exception:
                pass
    else:
        _state["msg"] = "Cable connected, no IP (DHCP?)" if _state["link"] else "No cable / no link"
    return bool(_state["ip"])


def lan_state():
    """For the LAN symbol (without a copy of _state): 'up' | 'link' | 'off', None without module or switched off."""
    s = _state
    if not s["present"] or not s["enabled"]:
        return None
    return "up" if s["ip"] else ("link" if s["link"] else "off")


def present():
    """True if the LAN module was found at the start. The Tab5 also runs without the module, only
    over WiFi -- then the W5500 is ignored until the next start (no symbol, no checks)."""
    return bool(_state["present"])


def brief():
    """Short form for the heartbeat line: "<IP or ->/<status of network.LAN or ?>", "none" without module."""
    if not _state["present"]:
        return "none"
    st = "?"
    if _nic is not None:
        try:
            st = str(_nic.status())
        except Exception:
            pass
    return "{}/{}".format(_state["ip"] or "-", st)


def restart():
    """Switch the W5500 off and on again (lan_guard when it hangs). -> True if without error."""
    if _nic is None:
        return False
    try:
        _nic.active(False)
        time.sleep_ms(300)
        _nic.active(True)
        return True
    except Exception as ex:
        print("LAN restart:", repr(ex))
        return False


def up():
    return bool(_state["present"] and _state["ip"])


def ip():
    return _state["ip"]


def info():
    return dict(_state)
