"""Brightness and volume: web interface, darker while locked, silent at 0."""
import json
import types

import M5
import pytest

import config_store
import display_lock as L
import hal
import levels
from conftest import session_cookie
from helpers import request
from test_display_lock import _fresh, now, pad  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def _start():
    def clean():
        levels._NOW.clear()
        levels._NOW.update(light=None, volume=None)
        hal.VOLUME[0] = None
        M5.Lcd.brightness = 127
        L._S.update(pad=False, awake=True)
    clean()
    yield
    clean()


def post(d):
    st, _h, b = request("POST", "/api/levels", session_cookie(), d)
    return st, json.loads(b)


def test_web(demo):
    cfg, saved = demo
    levels.apply(cfg)
    assert M5.Lcd.brightness == 127 and hal.VOLUME[0] is None               # nothing chosen: as the firmware has set it
    st, _h, b = request("GET", "/api/levels", session_cookie())
    assert json.loads(b) == {"brightness": 50, "locked": 15, "volume": 50, "ok": True}
    assert request("GET", "/api/levels")[0] == 401
    for bad in ({"brightness": 0}, {"brightness": 4}, {"brightness": 101}, {"locked": -1}, {"locked": None}, {"volume": 101}, {"volume": "5"}, {"volume": True}):
        assert post(bad)[0] == 400, bad
    assert not saved
    assert post({"brightness": 100})[1]["brightness"] == 100 and M5.Lcd.brightness == 255
    n = hal.BEEP["n"]
    assert post({"volume": 40})[0] == 200 and hal.volume() == 102 and hal.BEEP["n"] == n + 1
    assert post({"volume": 0})[0] == 200 and hal.beep() is False and hal.BEEP["n"] == n + 1
    assert config_store.load_config()["levels"] == {"brightness": 100, "locked": 15, "volume": 0}
    c = json.loads(request("GET", "/api/config", session_cookie())[2])
    c["levels"]["brightness"] = 1
    assert request("POST", "/api/config", session_cookie(), c)[0] == 400
    assert config_store.DEFAULT_CONFIG["levels"] == {"brightness": None, "locked": 15, "volume": None}


def test_darker_while_locked(demo, now):  # noqa: F811
    cfg, _saved = demo
    cfg["levels"].update(brightness=60, locked=10)

    def light(ms=0):
        now[0] += ms
        L.check(cfg)
        levels.apply(cfg)
        return M5.Lcd.brightness
    L.used()
    assert light(3600000) == 153                                            # no lock: stays bright
    cfg["lock"].update(enabled=True, minutes=5)
    L.set_pin("2468")
    L.used()
    assert light() == 153 and light(L.AWAKE_MS) == 26
    now[0] -= 100000                                                        # ticks run over after some days: stays dark
    assert light() == 26
    L.used()
    L.gate("chats", cfg)
    assert light(L.AWAKE_MS) == 153                                         # keypad
    L.used()
    pad(cfg, "2", "4", "6", "8", "OK")
    L.gate("chats", cfg)
    assert light(4 * 60000) == 153 and light(60000) == 26                   # locks by itself and gets dark
    cfg["levels"].update(brightness=5, locked=80)
    assert light() == 13                                                    # never brighter than in use
    cfg["levels"]["locked"] = 0
    assert light() == 0 and levels.dark()


def test_volume_on_the_device(monkeypatch):
    calls = []
    spk = types.SimpleNamespace(v=64, isRunning=lambda: True, isPlaying=lambda: True, tone=lambda *a: calls.append((spk.v,) + a))
    spk.getVolume = lambda: spk.v
    spk.setVolume = lambda v: setattr(spk, "v", v)
    monkeypatch.setattr(hal, "IS_DEVICE", True)
    monkeypatch.setattr(M5, "Speaker", spk, raising=False)
    assert hal.beep(1000, 50) and calls == [(64, 1000, 50)]
    hal.VOLUME[0] = 200
    assert hal.beep(1000, 50) and calls[-1] == (200, 1000, 50)
    hal.VOLUME[0] = 0
    assert not hal.beep() and len(calls) == 2
