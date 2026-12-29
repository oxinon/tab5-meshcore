"""Display lock: PIN, time until it locks, keypad, clock page while locked, settings in the web interface.
The loop of main.py with the lock is tested in pc/mpy_flow.py."""
import json

import pytest

import app_screens as A
import auth
import config_store
import display_lock as L
import hal
import live_state
import screens
from conftest import session_cookie
from helpers import request
from test_app import loaded, render, tap  # noqa: F401 (loaded is a fixture)


@pytest.fixture(autouse=True)
def _fresh():
    L._PIN[0] = None
    L.lock()
    yield
    L._PIN[0] = None
    L.lock()


@pytest.fixture
def now(monkeypatch):
    t = [1000]
    for m in (hal, live_state):
        monkeypatch.setattr(m, "ticks_ms", lambda: t[0])
    return t


@pytest.fixture
def closed(loaded):  # noqa: F811
    cfg, m = loaded
    cfg["lock"].update(enabled=True, minutes=5)
    L.set_pin("2468")
    return cfg, m


def pad(cfg, *keys):
    for k in keys:
        r = tap(L.PAGE, cfg, L.PAD[L.KEYS.index(k)])
    return r


def test_off_by_default_and_not_without_a_pin(loaded):  # noqa: F811
    cfg, _m = loaded
    assert not L.check(cfg) and L.gate("chats", cfg) == "chats"
    cfg["lock"]["enabled"] = True                   # e.g. settings of another Tab5: nobody is locked out
    assert not L.locked(cfg) and L.gate("chats", cfg) == "chats"


def test_unlock_and_lock_again(closed, now):
    cfg, _m = closed
    assert L.check(cfg) and L.gate("clock", cfg) == "clock"
    for page in screens.active_screens()[1:]:
        assert L.gate(page, cfg) == L.PAGE and L.wanted() == page
    L.gate("contacts", cfg)
    tx = render(L.PAGE, cfg)
    assert "Display locked" in tx and "Enter the PIN" in tx and {"1", "9", "0", "OK", "Del"} <= set(tx)
    assert pad(cfg, "2", "4", "6", "DEL", "6", "8") is True
    assert render(L.PAGE, cfg, False) == ["8"]       # only the key that lights up, what was typed is shown as dots
    assert pad(cfg, "OK") == ("goto", "contacts") and not L.locked(cfg) and L._S["text"] == ""
    now[0] += 5 * 60000 - 1
    assert not L.check(cfg)
    L.used()
    now[0] += 5 * 60000 - 1
    assert not L.check(cfg)
    now[0] += 1
    assert L.check(cfg) and L.locked(cfg)


def test_pressed_key_lights_up(closed, now):
    cfg, _m = closed
    L.gate("chats", cfg)
    render(L.PAGE, cfg)
    for k in ("5", "DEL", "OK"):                    # OK without digits, too
        i = L.KEYS.index(k)
        screens.REFRESH_AT[0] = None
        assert pad(cfg, k) is True and screens.REFRESH_AT[0] == now[0] + 150
        render(L.PAGE, cfg, False)
        assert [n for n in range(12) if L._DRAWN[n]] == [i]
        render(L.PAGE, cfg, False)                  # the refresh after 150 ms
        assert not any(L._DRAWN[n] for n in range(12))


def test_wrong_pins_have_to_wait(closed, now):
    cfg, _m = closed
    L.gate("chats", cfg)
    for i in range(auth.FAIL_FREE):
        assert pad(cfg, "1", "1", "1", "1", "OK") is True and L.locked(cfg)
        assert i == auth.FAIL_FREE - 1 or "Wrong PIN" in render(L.PAGE, cfg)
    assert "Too many attempts, wait 30 s" in render(L.PAGE, cfg) and screens.shows_seconds(L.PAGE, cfg)
    assert pad(cfg, "2", "4", "6", "8", "OK") is True and L.locked(cfg)      # the right one does not help now
    now[0] += 30000
    assert pad(cfg, "2", "4", "6", "8", "OK") == ("goto", "chats") and not auth._fails


def test_usb_keyboard(closed):
    cfg, _m = closed
    assert screens.key("clock", "F2", cfg) == ("goto", "chats")
    L.gate("chats", cfg)
    assert screens.key(L.PAGE, "ESC", cfg) == ("goto", "clock") and screens.key(L.PAGE, "x", cfg) is False
    for k in ("2", "4", "7", "BACKSPACE", "6", "8"):
        assert screens.key(L.PAGE, k, cfg) is True
    assert screens.key(L.PAGE, "ENTER", cfg) == ("goto", "chats")


def test_clock_hides_messages(closed):
    cfg, m = closed
    n = m.unread()[0]
    texts = [x["text"] for c in m.store.chats.values() for x in c["msgs"]]
    tx = render("clock", cfg)
    assert "{} new messages".format(n) in tx and "Tap here to unlock" in tx
    assert not [t for t in tx for x in texts if len(t) > 5 and x.startswith(t.rstrip("."))]
    x, y = A.CC_MSG[0] + 50, A.CC_ROW_Y + 10
    assert screens.touch("clock", x, y, cfg) == ("goto", "chats")
    cfg["lock"]["messages"] = True
    tx = render("clock", cfg)
    assert "Tap here to unlock" not in tx and A.CC_CHATS
    assert screens.touch("clock", x, y, cfg) == ("goto", "chats")
    assert A.S["chat"] is None and m.unread()[0] == n       # nothing was opened or marked as read


def test_keypad_fits_in_both_positions():
    try:
        for portrait, w, end in ((False, 1280, 636), (True, 720, 1124)):
            screens.arrange(portrait)
            for x, y, bw, bh in L.PAD:
                assert x >= 0 and x + bw <= w and y > screens.TOP and y + bh < end
            assert portrait or L.TEXT_X + L.TEXT_W < L.PAD[0][0]
            assert not portrait or L.TEXT_Y + 270 < L.PAD[0][1]
    finally:
        screens.arrange(False)


def test_web(demo):
    cfg, saved = demo
    ck = session_cookie()

    def post(d):
        st, _h, b = request("POST", "/api/lock", ck, d)
        return st, json.loads(b)
    assert request("GET", "/api/lock")[0] == 401
    viewer = "Cookie: sid={}\r\n".format(auth.login("x", "v", "viewer"))
    assert request("POST", "/api/lock", viewer, {"enabled": False})[0] == 403
    assert post({"enabled": True, "minutes": 5}) == (400, {"ok": False, "msg": "Please set a PIN first"})
    for bad in ({"pin": "123"}, {"pin": "123456789"}, {"pin": "12a4"}, {"pin": "²²²²"}, {"minutes": 0}, {"minutes": 241}, {"minutes": "5"}, {"minutes": True}):
        assert post(dict({"enabled": True, "minutes": 5}, **bad))[0] == 400, bad
    assert not saved and not cfg["lock"]["enabled"] and not L.has_pin()
    st, j = post({"enabled": True, "minutes": 7, "messages": False, "pin": "2468"})
    assert st == 200 and j == {"enabled": True, "minutes": 7, "messages": False, "has_pin": True, "ok": True}
    assert L.locked(cfg) and config_store.load_config()["lock"] == {"enabled": True, "minutes": 7, "messages": False}
    L._PIN[0] = None                                        # after a restart
    L.gate("chats", cfg)
    assert L.locked(cfg) and pad(cfg, "2", "4", "6", "8", "OK") == ("goto", "chats")
    assert post({"enabled": True, "minutes": 9})[0] == 200 and not L.locked(cfg)       # other settings: stays open
    assert post({"enabled": True, "minutes": 9, "pin": "13579"})[0] == 200 and L.locked(cfg)
    raw = open(config_store.path(L.FILE)).read()
    assert "13579" not in raw and "13579" not in request("GET", "/api/config", ck)[2].decode()
    c = json.loads(request("GET", "/api/config", ck)[2])
    assert "hash" not in json.dumps(c)
    c["lock"]["minutes"] = 0
    assert request("POST", "/api/config", ck, c)[0] == 400
