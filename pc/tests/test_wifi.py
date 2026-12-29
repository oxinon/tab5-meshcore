"""WiFi: search and change of the network while running, the page on the display. With a simulated WiFi chip."""
import asyncio
import json
import time

import pytest

import app
import app_screens as A
import live_state
import screens
import wifi_manager as W
import wifi_page as WP
from test_app import api, loaded, render, tap  # noqa: F401 (loaded is a fixture)

PW = "sehr \\geheim{1}"


class Chip:
    """network.WLAN(STA_IF) and the module `network` in one"""
    STA_IF, AP_IF, STAT_WRONG_PASSWORD, STAT_NO_AP_FOUND, STAT_CONNECTING = 0, 1, 202, 201, 1001
    PM_NONE = 0

    def __init__(self):
        self.on, self.now, self.stat, self.calls = True, "Heimnetz", 1010, []
        self.air = {"Heimnetz": "altes-passwort", "Garten": PW, "Offen": ""}

    def WLAN(self, _which):
        return self

    def active(self, v=None):
        if v is None:
            return self.on
        self.on = v

    def config(self, *a, **k):
        return 0

    def isconnected(self):
        return bool(self.now)

    def ifconfig(self, v=None):
        if v is not None:
            self.calls.append(v)
        return ("192.0.2.7" if self.now else "0.0.0.0", "255.255.255.0", "192.0.2.1", "192.0.2.1")

    def status(self, *_a):
        return self.stat

    def disconnect(self):
        self.now = None

    def connect(self, ssid, pw):
        self.calls.append(ssid)
        ok = self.air.get(ssid) == pw
        self.now, self.stat = (ssid, 1010) if ok else (None, self.STAT_WRONG_PASSWORD if ssid in self.air else self.STAT_NO_AP_FOUND)

    def scan(self):
        time.sleep(0.3)                             # blocks like the firmware
        return [(b"Garten", b"", 1, -70, 3, False), (b"Heimnetz", b"", 1, -50, 3, False), (b"Garten", b"", 6, -60, 3, False),
                (b"Offen", b"", 1, -80, 0, False), (b"\xff\xfe", b"", 1, -40, 3, False), (b"", b"", 1, -30, 3, False)]


@pytest.fixture
def chip(loaded, monkeypatch):  # noqa: F811
    cfg, _m = loaded
    c = Chip()
    monkeypatch.setattr(W, "network", c)
    monkeypatch.setattr(W, "JOIN_S", 1)
    monkeypatch.setattr(W, "stop_ap", lambda: c.calls.append("ap off"))
    monkeypatch.setitem(live_state.STATE, "net", {"mode": "sta", "ip": "192.0.2.7", "ssid": "Heimnetz", "sta_ok": True})
    cfg["wifi"].update(mode="sta", ssid="Heimnetz", password="altes-passwort")
    WP.close()
    WP.S.update(busy="", nets=None)
    yield cfg, c
    WP.close()


def test_scan_does_not_block(chip):
    cfg, c = chip

    async def main():
        ticks = []

        async def tick():
            while True:
                ticks.append(1)
                await asyncio.sleep(0.01)
        t = asyncio.create_task(tick())
        job = asyncio.create_task(W.scan())
        await asyncio.sleep(0.05)
        with pytest.raises(OSError):
            await W.scan()                          # only one at a time
        assert W.BUSY[0]
        nets = await job
        t.cancel()
        return nets, len(ticks)
    nets, n = asyncio.run(main())
    assert nets == [("Heimnetz", -50, False), ("Garten", -60, False), ("Offen", -80, True)] and n > 15 and not W.BUSY[0]
    c.on = False
    asyncio.run(W.scan())
    assert c.on is False                            # switched off again
    c.scan = lambda: 1 / 0
    with pytest.raises(OSError):
        asyncio.run(W.scan())
    assert not W.BUSY[0]


def test_join(chip, capsys):
    cfg, c = chip
    saved = []
    cfg["wifi"]["static"] = {"enabled": True, "ip": "192.0.2.50", "netmask": "255.255.255.0", "gateway": "192.0.2.1", "dns": "192.0.2.1"}
    W._static_active = True
    ok, text = asyncio.run(W.join(cfg, "Garten", PW, lambda: saved.append(1)))
    assert ok and "192.0.2.7" in text and saved == [1] and cfg["wifi"]["ssid"] == "Garten" and cfg["wifi"]["password"] == PW
    assert not cfg["wifi"]["static"]["enabled"] and cfg["wifi"]["static"]["ip"] == "192.0.2.50" and "dhcp" in c.calls and "ap off" in c.calls
    assert live_state.STATE["net"]["ssid"] == "Garten" and not W.BUSY[0] and PW not in capsys.readouterr().out


def test_join_fails(chip, monkeypatch):
    cfg, c = chip
    old, saved = json.dumps(cfg["wifi"]), []
    ok, text = asyncio.run(W.join(cfg, "Keller", "irgendwas", lambda: saved.append(1)))
    assert not ok and text == "The network was not found" and not saved and json.dumps(cfg["wifi"]) == old
    assert c.now == "Heimnetz" and live_state.STATE["net"]["ssid"] == "Heimnetz" and not W.BUSY[0]          # the old one again
    monkeypatch.setattr(W, "JOIN_S", 6)
    assert asyncio.run(W.join(cfg, "Garten", "falsches-pw", lambda: saved.append(1))) == (False, "Wrong password")
    c.connect = lambda *a: 1 / 0
    ok, text = asyncio.run(W.join(cfg, "Garten", PW, lambda: saved.append(1)))
    assert not ok and PW not in text and not saved and not W.BUSY[0]


def run_jobs():
    async def main():
        while app.JOBS:
            await app.JOBS.pop(0)
    asyncio.run(main())


@pytest.mark.parametrize("upright", (False, True))
def test_page(chip, upright, monkeypatch):
    cfg, c = chip
    if upright:
        import hal
        import M5
        import test_app
        from test_upright import D
        monkeypatch.setattr(test_app, "D", D)
        M5.Lcd.text_pos = []
        screens.arrange(True)
    try:
        assert "WiFi" in render("system", cfg)
        assert tap("system", cfg, screens.WIFI_BTN) == "full" and WP.is_open() and screens.resumable("system")
        assert "Searching ..." in render("system", cfg)
        assert screens.touch("system", 100, A.CON_Y + 20, cfg) is False
        run_jobs()
        tx = render("system", cfg, False)
        assert "Heimnetz" in tx and "Garten" in tx and any("connected" in t for t in tx) and any("open" in t for t in tx)
        assert screens.touch("system", 100, A.CON_Y + A.SET_ROW + 10, cfg) == "full" and WP.S["pick"][0] == "Garten"
        assert "Garten" in render("system", cfg)
        assert screens.key("system", "a", cfg) is True and tap("system", cfg, A.N_CREATE) is True and not app.JOBS
        assert "The password has at least 8 characters" in render("system", cfg, False)
        WP.S["text"] = ""

        def press(k):
            b = [b for kk, _l, b in A.KB.keys(A.KB_Y) if kk == k][0]
            assert tap("system", cfg, b) is True
        for k in ("s", "e", "h", "r", " ", "RARE", "\\", "SIGNS", "g", "e", "h", "e", "i", "m", "RARE", "{", "SIGNS", "SIGNS", "1", "RARE", "}"):
            press(k)
        assert WP.S["text"] == PW
        assert not any(PW in t for t in render("system", cfg, False))
        assert tap("system", cfg, A.N_KINDS[0]) is True and any("geheim" in t for t in render("system", cfg, False))
        press("DONE")
        assert screens.key("system", "ESC", cfg) is False                   # cannot be left while connecting
        run_jobs()
        assert cfg["wifi"]["ssid"] == "Garten" and WP.S["pick"] is None and WP.S["text"] == ""
        assert any("Connected, address" in t for t in render("system", cfg, False))
        screens.on_nav("system")
        assert not WP.is_open()
    finally:
        if upright:
            M5.Lcd.setRotation(hal.ROTATION_LANDSCAPE)
            screens.arrange(False)


def test_saved_password_and_open_network(chip):
    cfg, c = chip
    WP.S.update(on=True, pick=("Heimnetz", -50, False), text="")
    assert WP._connect() and app.JOBS
    run_jobs()
    assert WP.S["note"][1] and c.now == "Heimnetz"
    WP.S.update(pick=("Offen", -80, True), text="")
    WP._write("x")
    assert WP.S["text"] == "" and WP._connect()
    run_jobs()
    assert cfg["wifi"]["ssid"] == "Offen" and cfg["wifi"]["password"] == ""


def test_web_search(chip):
    st, d = api("GET", "/api/wifi-scan")
    assert st == 200 and d["ok"] and [n["ssid"] for n in d["networks"]] == ["Heimnetz", "Garten", "Offen"]
