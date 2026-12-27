"""NTP while running (ntp_clock.sync_async): must not stop the asyncio loop."""
import asyncio
import socket
import struct
import threading
import time

import ntp_clock


def _server(answer=True):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(3)

    def run():
        try:
            q, addr = s.recvfrom(48)
            if answer:
                r = bytearray(48)
                r[0] = 0x1C
                struct.pack_into(">I", r, 40, int(time.time()) + ntp_clock._NTP_1900)
                s.sendto(r, addr)
        except OSError:
            pass
        finally:
            s.close()
    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1]


def _run(port, timeout_ms, host="127.0.0.1", dns=None):
    ntp_clock.PORT = port
    ntp_clock._resolved.update(host=None, addr=None)
    ntp_clock.configure({"time": {"ntp_server": host}})
    ticks = [0]

    async def ticker():                       # does the loop go on?
        while True:
            await asyncio.sleep(0.01)
            ticks[0] += 1

    async def go():
        t = asyncio.ensure_future(ticker())
        ok = await ntp_clock.sync_async(dns, timeout_ms=timeout_ms)
        t.cancel()
        return ok
    try:
        return asyncio.run(go()), ticks[0]
    finally:
        ntp_clock.PORT = 123
        ntp_clock.DNS_PORT = 53
        ntp_clock.configure(None)


def test_sync_async_sets_ntp():
    ntp_clock._ntp_ok = False
    ok, _ = _run(_server(), 2000)
    assert ok
    assert ntp_clock.ntp_ok() and ntp_clock.source() == "ntp"


def test_sync_async_timeout_does_not_block():
    ntp_clock._ntp_ok = False
    t0 = time.monotonic()
    ok, ticks = _run(_server(answer=False), 500)
    assert not ok and not ntp_clock.ntp_ok()
    assert time.monotonic() - t0 < 1.5
    assert ticks >= 20                         # other tasks ran while waiting


def _dns_server(ip="127.0.0.1"):
    """Answers an A request; the answer refers to the name by a pointer (0xC00C)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(3)

    def run():
        try:
            q, addr = s.recvfrom(512)
            qid = struct.unpack(">H", q[:2])[0]
            r = struct.pack(">HHHHHH", qid, 0x8180, 1, 1, 0, 0) + q[12:]
            r += struct.pack(">HHHIH", 0xC00C, 1, 1, 60, 4) + bytes(int(x) for x in ip.split("."))
            s.sendto(r, addr)
        except OSError:
            pass
        finally:
            s.close()
    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1]


def test_sync_async_with_own_dns_lookup():
    ntp_clock._ntp_ok = False
    ntp_clock.DNS_PORT = _dns_server()
    ok, _ = _run(_server(), 2000, host="ntp.example.test", dns="127.0.0.1")
    assert ok and ntp_clock.ntp_ok()


def test_dns_answer_parsing():
    q = ntp_clock._dns_query("pool.ntp.org", 0x1234)
    cname = struct.pack(">HHHIH", 0xC00C, 5, 1, 60, 2) + b"\xc0\x0c"
    a = struct.pack(">HHHIH", 0xC00C, 1, 1, 60, 4) + bytes((10, 1, 2, 3))
    r = struct.pack(">HHHHHH", 0x1234, 0x8180, 1, 2, 0, 0) + bytes(q[12:]) + cname + a
    assert ntp_clock._dns_answer(r, 0x1234) == "10.1.2.3"
    assert ntp_clock._dns_answer(r, 0x9999) is None                     # foreign id
    nx = struct.pack(">HHHHHH", 0x1234, 0x8183, 1, 0, 0, 0) + bytes(q[12:])
    assert ntp_clock._dns_answer(nx, 0x1234) is None                    # NXDOMAIN
