"""
Self-healing of the LAN and watchdog of the loop.

Reason: in an endurance test the LAN module (W5500 on the M5-Bus) stopped answering with the cable plugged in, the
asyncio loop was held up for minutes and the device was dead until the reset the next morning (~9 h).
A cable that is pulled out however is recognised cleanly (status 4, nothing blocks).

Procedure (every CHECK_S, only if the LAN has an IP address):
  1. Probe: DNS request over UDP, bound to the LAN address. Target: the gateway (routers answer DNS, measured 190 ms),
     otherwise the DNS server of the LAN. Every answer counts (also "name unknown"). Nothing is done before the probe
     has worked once since the start -- if the target never answers, the self-healing stays idle ("probe never ok").
  2. Hanging = probe without an answer PROBE_FAILS times in a row AND no data source has answered for dead_s
     (httpc.last_ok_age_s). If only a source fails, the probe is still answered -> nothing happens.
  3. Step 1: switch the W5500 off and on again (eth.restart).
  4. Step 2: still hanging after RESTART_WAIT_S -> restart the Tab5, at most once per reboot_min_s
     (time in lan_guard.json). Every action is written to restarts.log (last 30 lines) and to the USB console.

Watchdog: machine.WDT with watchdog_s; perf.run feeds it every 100 ms. If the loop hangs longer, the Tab5 restarts
(at the next start "watchdog" is in restarts.log). When the application is stopped (Ctrl+C for
installing), it is set to RELAX_MS so that it does not trigger while files are copied.

Settings "lan_guard": enabled, dead_s, reboot_min_s, watchdog_s (0 = off).
"""

import socket
import struct

try:
    import machine
except ImportError:              # PC
    machine = None

import hal
import eth
import httpc
import config_store
import ntp_clock

CHECK_S = 30
PROBE_FAILS = 3
PROBE_MS = 2000
RESTART_WAIT_S = 90
RELAX_MS = 24 * 3600 * 1000
LOG_LINES = 30
DEFAULTS = {"enabled": True, "dead_s": 180, "reboot_min_s": 3600, "watchdog_s": 90}

STATE = {"probe_ok_once": False, "probe_fails": 0, "stage": 0, "w5500_restarts": 0, "last": "",
         "data_age_s": None, "target": None}
_T = {"stage": None}
_WDT = [None]
_CFG = [None]


def settings(cfg):
    g = dict(DEFAULTS)
    g.update(cfg.get("lan_guard") or {})
    return g


def _now_text():
    try:
        lt = ntp_clock.local_time(_CFG[0] or {})[0] if ntp_clock.is_synced() else None
    except Exception:
        lt = None
    if lt:
        return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(*lt[:6])
    return "up {} s".format(hal.ticks_ms() // 1000)


def log(msg):
    """Line to the USB console and to the end of restarts.log (at most LOG_LINES lines)."""
    line = "{} {}".format(_now_text(), msg)
    print("lan_guard:", line)
    STATE["last"] = line
    p = config_store.path("restarts.log")
    try:
        try:
            with open(p) as f:
                lines = f.read().split("\n")
        except OSError:
            lines = []
        lines = [x for x in lines if x][-(LOG_LINES - 1):] + [line]
        with open(p, "w") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as e:
        print("lan_guard: log:", e)


def read_log():
    try:
        with open(config_store.path("restarts.log")) as f:
            return [x for x in f.read().split("\n") if x]
    except OSError:
        return []


def boot_note():
    """At the start: restart by watchdog (WDT_RESET) or panic/brownout (HARD_RESET) into restarts.log."""
    try:
        c = machine.reset_cause()
        for k in ("WDT_RESET", "HARD_RESET"):
            if c == getattr(machine, k, -99):
                log("boot after {} (reset_cause {}{})".format(k, c, ", software reset or panic" if k == "HARD_RESET" else ""))
    except Exception:
        pass


# ---------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------
def probe_target():
    i = eth.info()
    for k in ("gateway", "dns"):          # gateway first: 8.8.8.8 as DNS depends on the internet, not on the LAN
        v = i.get(k)
        if v and v != "0.0.0.0":
            return v
    return None


async def probe(src_ip, target, timeout_ms=PROBE_MS):
    """DNS request from src_ip (LAN) to target:53; True for every matching answer."""
    qid = hal.ticks_ms() & 0xFFFF
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + b"\x09localhost\x00\x00\x01\x00\x01"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        try:
            s.bind((src_ip, 0))            # over the LAN, not over the WiFi in the same network
        except OSError:
            pass
        s.sendto(q, (target, 53))
        waited = 0
        while waited < timeout_ms:
            await hal.sleep_ms(50)
            waited += 50
            try:
                msg = s.recv(512)
            except OSError:
                continue
            if len(msg) >= 2 and struct.unpack(">H", msg[:2])[0] == qid:
                return True
        return False
    except OSError:
        return False
    finally:
        s.close()


# ---------------------------------------------------------------------
# Decision (can be tested without a network)
# ---------------------------------------------------------------------
def decide(g, probe_ok, data_age_s, now_s, last_reboot_unix, unix_now):
    """Next step: None | 'recovered' | 'w5500' | 'reboot' | 'reboot_suppressed'. Updates STATE."""
    st = STATE
    st["data_age_s"] = data_age_s
    if probe_ok:
        st["probe_ok_once"] = True
        st["probe_fails"] = 0
        if st["stage"]:
            st["stage"] = 0
            return "recovered"
        return None
    st["probe_fails"] += 1
    if not g.get("enabled", True) or not st["probe_ok_once"] or st["probe_fails"] < PROBE_FAILS:
        return None
    if data_age_s is not None and data_age_s < g["dead_s"]:
        return None
    if st["stage"] == 0:
        st["stage"] = 1
        _T["stage"] = now_s
        return "w5500"
    if st["stage"] == 1 and now_s - _T["stage"] >= RESTART_WAIT_S:
        st["stage"] = 2
        if last_reboot_unix and unix_now and unix_now - last_reboot_unix < g["reboot_min_s"]:
            return "reboot_suppressed"
        return "reboot"
    return None


def _last_reboot():
    try:
        import json
        with open(config_store.path("lan_guard.json")) as f:
            return json.load(f).get("reboot_unix")
    except Exception:
        return None


def _save_reboot(unix):
    import json
    with open(config_store.path("lan_guard.json"), "w") as f:
        json.dump({"reboot_unix": unix}, f)


def _unix():
    try:
        return ntp_clock.unix_time() if ntp_clock.is_synced() else None
    except Exception:
        return None


async def run(get_cfg):
    last_reboot = _last_reboot()           # read once; new after a restart anyway
    while True:
        await hal.sleep_ms(CHECK_S * 1000)
        cfg = get_cfg()
        _CFG[0] = cfg
        g = settings(cfg)
        ip = eth.ip()
        if not g.get("enabled", True) or not ip or not eth.present():     # without LAN module: nothing to do
            STATE["probe_fails"] = 0
            STATE["stage"] = 0
            continue
        target = probe_target()
        STATE["target"] = target
        if not target:
            continue
        ok = await probe(ip, target)
        age = httpc.last_ok_age_s()
        act = decide(g, ok, age, hal.ticks_ms() // 1000, last_reboot, _unix())
        if act == "recovered":
            log("LAN answers again (after W5500 restart)")
        elif act == "w5500":
            STATE["w5500_restarts"] += 1
            log("LAN hang: no answer from {} {}x, sources silent {} s -> W5500 restart ({})".format(
                target, STATE["probe_fails"], age, eth.brief()))
            eth.restart()
        elif act == "reboot_suppressed":
            log("LAN still hung -> reboot suppressed (last auto reboot < {} s ago)".format(g["reboot_min_s"]))
        elif act == "reboot":
            log("LAN still hung {} s after W5500 restart -> reboot".format(RESTART_WAIT_S))
            try:
                _save_reboot(_unix() or 0)
            except Exception:
                pass
            await hal.sleep_ms(500)
            hal.before_reset()
            machine.reset()


# ---------------------------------------------------------------------
# Watchdog
# ---------------------------------------------------------------------
def watchdog_start(cfg):
    s = int(settings(cfg).get("watchdog_s") or 0)
    if s <= 0 or not hal.IS_DEVICE:
        return False
    try:
        _WDT[0] = machine.WDT(timeout=s * 1000)
        print("watchdog: {} s".format(s))
        return True
    except Exception as e:
        print("watchdog:", e)
        return False


def feed():
    w = _WDT[0]
    if w is not None:
        w.feed()


def watchdog_relax():
    """When the application is stopped: watchdog to RELAX_MS (it cannot be switched off)."""
    if _WDT[0] is None:
        return
    try:
        _WDT[0] = machine.WDT(timeout=RELAX_MS)
        _WDT[0].feed()
        print("watchdog relaxed")
    except Exception as e:
        print("watchdog relax:", e)
