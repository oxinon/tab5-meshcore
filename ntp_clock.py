"""Time of day.

In access point mode the device normally has NO internet. So the time comes from one
of three sources (in this order):

  1. "rtc"     -- the system time is already plausible after booting (the firmware
                  takes it from the built-in, battery-backed RTC chip)
  2. "ntp"     -- always in station mode (and again regularly), in access point mode
                  optionally for a moment while booting through the home WiFi, see
                  wifi_manager.setup()
  3. "browser" -- as soon as somebody opens the web interface, the browser sends its
                  time (POST /api/time) -- if the time of the device is wrong or
                  differs by more than 60 s, it is taken over.

Then the RTC chip is set too (best effort), so that the time survives a
restart or power failure.

Local time with automatic EU summer time (last Sunday in March 01:00 UTC to
last Sunday in October 01:00 UTC).
"""

import struct
import time

import hal

# Built-in modules at module level: an import in a function costs
# ~130 ms on slower devices (Core2, measured).
try:
    import socket as _socket
except ImportError:  # pragma: no cover
    _socket = None
try:
    import machine as _machine
except ImportError:  # CPython
    _machine = None

_source = None  # None / "rtc" / "ntp" / "browser"

# Some MicroPython ports count time.time() from 1970, others from 2000.
_EPOCH_OFFSET = 0 if time.gmtime(0)[0] == 1970 else 946684800
_MIN_VALID_YEAR = 2025


def _time_plausible():
    return time.gmtime()[0] >= _MIN_VALID_YEAR


def check_rtc_at_boot():
    """Call after booting: if the system time is already plausible (from the
    RTC chip), it counts as set."""
    global _source
    if _source is None and _time_plausible():
        _source = "rtc"
    return _source


_cfg = None        # running configuration (configure), for the NTP server
_ntp_ok = False    # set by NTP at least once since the start
_ntp_last = None   # time.ticks_ms() of the last successful NTP sync


def configure(cfg):
    """Remember the configuration (main.py at the start); the NTP server is in time.ntp_server."""
    global _cfg
    _cfg = cfg


def server(cfg=None):
    """NTP server: time.ntp_server (e.g. a time server in the own network), otherwise pool.ntp.org."""
    tc = ((cfg or _cfg or {}).get("time") or {})
    host = str(tc.get("ntp_server") or "").strip()
    return host or "pool.ntp.org"


def sync(retries=3):
    """NTP sync (only useful while there is a network). Server see server()."""
    global _source, _ntp_ok, _ntp_last
    try:
        import ntptime
    except ImportError:
        return False
    ntptime.host = server()
    for i in range(retries):
        try:
            ntptime.settime()
            _source = "ntp"
            _ntp_ok = True
            try:
                _ntp_last = time.ticks_ms()
            except AttributeError:
                _ntp_last = 0
            _write_hw_rtc()
            return True
        except Exception:
            if i + 1 < retries:
                time.sleep(1)
    return False


_NTP_1900 = 2208988800          # seconds from 1900 (NTP) to 1970 (Unix)
PORT = 123                      # tests set a free port
DNS_PORT = 53
_resolved = {"host": None, "addr": None}
DNS = {"server": None}   # DNS server of the network (set by main.net_task), for lookup()
_ips = {}                # name -> IP address (lookup), dropped on errors (forget)


def _is_ip(host):
    parts = host.split(".")
    return len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts)


def _dns_query(host, qid):
    q = bytearray(struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0))   # recursion desired
    for label in host.split("."):
        q.append(len(label))
        q.extend(label.encode())
    q.extend(b"\x00\x00\x01\x00\x01")       # end of the name, type A, class IN
    return q


def _skip_name(msg, i):
    while True:
        n = msg[i]
        if n == 0:
            return i + 1
        if n >= 0xC0:                           # pointer to an earlier name
            return i + 2
        i += n + 1


def _dns_answer(msg, qid):
    """First IPv4 address (A record) of a DNS answer, otherwise None."""
    if len(msg) < 12:
        return None
    rid, flags, qd, an = struct.unpack(">HHHH", msg[:8])
    if rid != qid or not flags & 0x8000 or flags & 0x000F:
        return None
    i = 12
    for _ in range(qd):
        i = _skip_name(msg, i) + 4
    for _ in range(an):
        i = _skip_name(msg, i)
        typ, cls, _ttl, rdlen = struct.unpack(">HHIH", msg[i:i + 10])
        i += 10
        if typ == 1 and cls == 1 and rdlen == 4:
            return ".".join(str(b) for b in msg[i:i + 4])
        i += rdlen
    return None


async def _udp_ask(addr, data, timeout_ms, ok):
    """Send a UDP request and wait for an answer without stopping the loop.
    ok(answer) -> result or None (keep waiting). -> result or None."""
    s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        s.sendto(data, addr)
        waited = 0
        while waited < timeout_ms:
            await hal.sleep_ms(50)
            waited += 50
            try:
                msg = s.recv(512)
            except OSError:                     # no answer yet
                continue
            r = ok(msg)
            if r is not None:
                return r
        return None
    finally:
        s.close()


async def lookup(host, dns=None, timeout_ms=2000):
    """Name -> IP address without stopping the loop (own DNS request over UDP to the
    DNS server of the network; getaddrinfo blocks up to ~10 s in MicroPython). Remembered
    until forget(host). Without a known DNS server: getaddrinfo (may block)."""
    if _is_ip(host):
        return host
    ip = _ips.get(host)
    if ip:
        return ip
    dns = dns or DNS["server"]
    if dns and _is_ip(dns) and dns != "0.0.0.0":
        qid = (time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.time() * 1000)) & 0xFFFF
        ip = await _udp_ask((dns, DNS_PORT), _dns_query(host, qid), timeout_ms,
                            lambda m: _dns_answer(m, qid))
        if ip is None:
            raise OSError("no DNS answer for " + host)
    else:
        ip = _socket.getaddrinfo(host, 80, _socket.AF_INET, _socket.SOCK_STREAM)[0][-1][0]   # IPv4 only
    _ips[host] = ip
    return ip


def forget(host):
    _ips.pop(host, None)


async def _resolve(host, dns=None, timeout_ms=2000):
    """Address of the NTP server, resolved once and remembered. With a known DNS server
    (dns, e.g. of the LAN) an own UDP request asks for it -- getaddrinfo blocks in
    MicroPython and once stopped everything for ~10 s right after a change of the network.
    An IP address as server (time.ntp_server) needs no DNS."""
    if _resolved["host"] == host and _resolved["addr"] is not None:
        return _resolved["addr"]
    forget(host)                                # NTP pool: ask again whenever it is resolved again
    ip = await lookup(host, dns, timeout_ms)
    addr = _socket.getaddrinfo(ip, PORT)[0][-1]   # IP address: without DNS, at once
    _resolved.update(host=host, addr=addr)
    return addr


def _ntp_secs(msg):
    secs = struct.unpack(">I", msg[40:44])[0] if len(msg) >= 48 else 0
    return secs or None


async def sync_async(dns=None, timeout_ms=2000):
    """NTP sync while running, without stopping the asyncio loop
    (ntptime.settime() blocks for up to some seconds while waiting for the answer).
    dns: DNS server for the name of the NTP server (otherwise getaddrinfo).
    -> True if a valid answer came."""
    global _source, _ntp_ok, _ntp_last
    if _socket is None:
        return False
    try:
        addr = await _resolve(server(), dns, timeout_ms)
    except Exception as e:
        print("NTP: name lookup failed:", e)
        return False
    q = bytearray(48)
    q[0] = 0x1B                                 # LI 0, version 3, mode 3 (client)
    try:
        secs = await _udp_ask(addr, q, timeout_ms, _ntp_secs)
    except Exception as e:
        print("NTP:", repr(e))
        secs = None
    if secs is None:
        _resolved["addr"] = None                # resolve again next time (the pool changes)
        return False
    set_from_unix(secs - _NTP_1900, "ntp", max_drift_s=1)
    _source = "ntp"
    _ntp_ok = True
    _ntp_last = time.ticks_ms() if hasattr(time, "ticks_ms") else 0
    return True


def ntp_ok():
    """Set by NTP since the start?"""
    return _ntp_ok


def unix_ms():
    """Unix time in milliseconds (UTC)."""
    try:
        return time.time_ns() // 1000000 + _EPOCH_OFFSET * 1000
    except AttributeError:
        return int(time.time()) * 1000 + _EPOCH_OFFSET * 1000


def unix_time():
    return time.time() + _EPOCH_OFFSET


def set_from_unix(epoch_s, source="browser", max_drift_s=60):
    """Sets the system time (UTC) from a Unix timestamp -- but only if the
    current time is implausible or differs too much. Returns True if
    it was set."""
    global _source
    epoch_s = int(epoch_s)
    if _time_plausible() and abs(unix_time() - epoch_s) <= max_drift_s:
        if _source is None:
            _source = source
        return False
    tm = time.gmtime(epoch_s - _EPOCH_OFFSET)
    try:
        # (year, month, day, weekday, hours, minutes, seconds, subseconds)
        _machine.RTC().datetime((tm[0], tm[1], tm[2], tm[6], tm[3], tm[4], tm[5], 0))
    except Exception as e:
        print("RTC set failed:", e)
        return False
    _source = source
    _write_hw_rtc()
    return True


def _write_hw_rtc():
    """Best effort: also set the battery-backed RTC chip (UIFlow2: hardware.RTC).
    If that fails, everything goes on normally, only the time is lost at a
    power failure."""
    try:
        from hardware import RTC as HwRTC  # UIFlow2
        tm = time.gmtime()
        HwRTC().datetime((tm[0], tm[1], tm[2], tm[6], tm[3], tm[4], tm[5], 0))
    except Exception as e:
        print("HW RTC write skipped:", e)


def is_synced():
    return _source is not None


def source():
    return _source


def _days_in_month(y, m):
    if m in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if m in (4, 6, 9, 11):
        return 30
    if (y % 4 == 0 and y % 100 != 0) or y % 400 == 0:
        return 29
    return 28


def _last_sunday(y, m):
    """only March and October (31 days each); weekday after Sakamoto, 0 = Sunday"""
    return 31 - (y + y // 4 - y // 100 + y // 400 + (2 if m == 3 else 6) + 31) % 7


def _is_dst_eu(y, m, d, hh):
    if m < 3 or m > 10:
        return False
    if 3 < m < 10:
        return True
    ls = _last_sunday(y, m)
    if m == 3:
        if d < ls:
            return False
        if d > ls:
            return True
        return hh >= 1
    else:
        if d < ls:
            return True
        if d > ls:
            return False
        return hh < 1


def _dst_for_epoch(t_utc, general):
    if not general.get("dst_auto", True):
        return False
    lt = time.gmtime(t_utc)
    return _is_dst_eu(lt[0], lt[1], lt[2], lt[3])


def local_time_from_epoch(t_utc, general):
    utc_offset = general.get("utc_offset", 1)
    dst = _dst_for_epoch(t_utc, general)
    offset_h = utc_offset + (1 if dst else 0)
    return time.gmtime(int(t_utc + offset_h * 3600))


_LT = [None, None, None]     # second, general dict, result (clock and status bar ask every second)


def local_time(cfg):
    """Returns (local time tuple, dst_active). Within the same second (and with the same settings)
    the same result without calculating again -- the summer time calculation allocates several tuples."""
    general = cfg.get("general", {})
    t_utc = time.time()
    c = _LT
    if c[0] == t_utc and c[1] is general and c[2] is not None:
        return c[2]
    r = (local_time_from_epoch(t_utc, general), _dst_for_epoch(t_utc, general))
    c[0], c[1], c[2] = t_utc, general, r
    return r


def local_str(cfg, t_dev=None):
    """Local time as 'YYYY-MM-DD HH:MM:SS' (epoch of the device like time.time())."""
    lt = local_time_from_epoch(time.time() if t_dev is None else t_dev, cfg.get("general", {}))
    return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(lt[0], lt[1], lt[2], lt[3], lt[4], lt[5])
