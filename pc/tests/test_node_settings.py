"""Settings of the node: reading, writing, limits, older firmware, pages on the display and the API."""
import pytest

import app
import app_screens as A
import mesh_proto as P
import node_settings as N
import screens
from helpers import request
from test_app import api, loaded, render, tap  # noqa: F401 (loaded is a fixture)
from test_mesh import _clock, play  # noqa: F401


def test_numbers_without_floats():
    for text, places, n in (("52.52", 6, 52520000), ("-0.000001", 6, -1), ("869.618", 3, 869618), ("7", 3, 7000), (" 13.4050 ", 6, 13405000), (".5", 3, 500)):
        assert P.integer(text, places) == n
    for n, text in ((-1, "-0.000001"), (52520000, "52.520000"), (0, "0.000000")):
        assert P.decimal(n, 6) == text
    for bad in ("", "-", "a", "1.2.3", "1e5", "--1", "1-2", "."):
        with pytest.raises(ValueError):
            P.integer(bad, 6)


def test_every_setting_reaches_the_node(tmp_path):
    async def story(node, m):
        async def ok(key, v, check):
            r = await N.change(m, key, v)
            assert r[0], (key, r)
            assert check(), key
            assert key in ("pin", "clock") or str(N.value(m, key)) == str(v), (key, N.value(m, key))
        assert len(N.table(m)) == len(N.TABLE) - 4                      # all contacts are added: the types are not shown
        await ok("name", "Küche", lambda: node.name == "Küche")
        await ok("position", "-33.856800, 151.215300", lambda: node.pos == (-33856800, 151215300))
        await ok("position", "", lambda: node.pos == (0, 0))
        await ok("gps", 1, lambda: node.vars["gps"] == "1")
        await ok("pin", "654321", lambda: node.pin == 654321)
        await ok("clock", 1, lambda: node.clock)
        node.clock += 9999
        assert "ahead" in (await N.change(m, "clock", 1))[1]
        await ok("tx_power", "-3", lambda: node.tx_power == -3)
        await ok("path_hash", 2, lambda: node.path_hash == 2)
        await ok("scope", "de", lambda: node.scope == "de")
        # one command for several settings: what the phone app changed meanwhile stays
        node.other = [2, 0b010101, 1, 0]
        await ok("acks", "1", lambda: node.other == [2, 0b010101, 1, 1])
        await ok("tele_loc", 2, lambda: node.other == [2, 0b011001, 1, 1])
        await ok("tele_env", 0, lambda: node.other == [2, 0b001001, 1, 1])
        await ok("share_pos", 0, lambda: node.other == [2, 0b001001, 0, 1])
        await ok("auto_add", 1, lambda: node.other == [3, 0b001001, 0, 1])
        assert len(N.table(m)) == len(N.TABLE)
        node.auto_add = [1, 3]
        await ok("add_repeater", 1, lambda: node.auto_add == [5, 3])
        await ok("overwrite", 0, lambda: node.auto_add == [4, 3])
        await ok("max_hops", 2, lambda: node.auto_add == [4, 2])
        # radio: the other three values and passing on messages stay
        node.radio_params = [433000, 125000, 9, 6]
        await ok("repeat", 1, lambda: node.repeat == 1 and node.radio_params == [433000, 125000, 9, 6])
        await ok("sf", 10, lambda: node.repeat == 1 and node.radio_params == [433000, 125000, 10, 6])
        r = await N.change(m, "freq", "869,618")
        assert not r[0] and "frequency" in r[1] and node.radio_params[0] == 433000
        await ok("repeat", 0, lambda: node.repeat == 0)
        await ok("freq", "869.618", lambda: node.radio_params == [869618, 125000, 10, 6])
        await ok("bw", 62500, lambda: node.radio_params[1] == 62500)
        for p in N.PRESETS:
            await ok("preset", "{},{},{},{}".format(*p[1:]), lambda p=p: node.radio_params == list(p[1:]))
        n = len(node.commands)
        for key, bad in (("name", ""), ("name", "ä" * 16), ("position", "91, 0"), ("position", "1"), ("position", "52,52 13,4"), ("pin", "12"), ("pin", "012345"), ("tx_power", "x"),
                         ("tx_power", "23"), ("tx_power", None), ("freq", "0"), ("freq", None), ("sf", 13), ("preset", "1,2"), ("preset", ""), ("acks", 2), ("gps", "x"), ("nothing", 1)):
            assert not (await N.change(m, key, bad))[0], (key, bad)
        assert len(node.commands) == n                                  # refused here, not by the node
        node.refuse[14] = 5
        assert (await N.change(m, "position", "1, 1")) == (False, "file error on the node")
    play(tmp_path, story)


def test_old_firmware_shows_less(tmp_path):
    async def story(node, m):
        keys = [t[0] for t in N.table(m)]
        assert "name" in keys and "freq" in keys and not {"repeat", "path_hash", "auto_add", "max_hops", "gps"} & set(keys)
        assert await N.change(m, "path_hash", 1) == (False, "not supported by this firmware")

    def before(node):
        node.version, node.auto_add, node.vars = 8, None, {}
    play(tmp_path, story, before)


@pytest.fixture
def ready(loaded):  # noqa: F811
    cfg, m = loaded
    m.extra, m.has_scope = {"add": (0, 0), "vars": {"gps": "0"}}, True
    A.on_nav("node")
    yield cfg, m
    A.on_nav("node")


def drop():
    n = len(app.JOBS)
    while app.JOBS:
        app.JOBS.pop().close()
    return n


def test_pages(ready):
    cfg, m = ready
    assert "Settings" in render("node", cfg) and tap("node", cfg, A.NODE_SET) == "full" and drop() == 1
    assert "Please wait ..." in render("node", cfg)
    row = (16, A.SET_Y, 600, 60)
    assert tap("node", cfg, row) is False                               # still reading
    A.S["set"]["busy"] = False
    tx = render("node", cfg)
    assert "Position in adverts" in tx and "52.520000, 13.405000" in tx and "****" in tx
    assert tap("node", cfg, row) == "full" and A.S["set"]["key"] == "name"
    render("node", cfg)
    for k in ("BACKSPACE", "ENTER"):
        assert screens.key("node", k, cfg) is True
    assert A.S["set"]["busy"] and drop() == 1
    A.S["set"]["busy"] = False
    assert screens.key("node", "ESC", cfg) == "full" and A.S["set"]["key"] is None
    # radio: only the second tap changes something, another option starts again
    assert tap("node", cfg, A.SET_TABS[1]) == "full" and "869.618" in render("node", cfg)
    assert tap("node", cfg, row) == "full"
    boxes = [b for _v, _t, b in A._set_options("preset")]
    render("node", cfg)
    assert tap("node", cfg, boxes[1]) is True and tap("node", cfg, boxes[2]) is True and not app.JOBS
    tx = render("node", cfg, False)
    assert "Really change?" in tx and any("cut the node off" in t for t in tx)
    assert tap("node", cfg, boxes[2]) is True and drop() == 1
    A.S["set"]["busy"] = False
    assert tap("node", cfg, boxes[0]) is True and A.S["set"]["key"] is None and not app.JOBS         # the present value: nothing to do
    # typed on the display; the keyboard starts with the digits
    assert tap("node", cfg, (16, A.SET_Y + A.SET_ROW, 600, 60)) == "full" and A.S["set"]["key"] == "freq" and A.KB.signs
    render("node", cfg)
    for k in ("DEL", ".", "DONE"):
        assert tap("node", cfg, next(b for kk, _l, b in A.KB.keys(A.KB_Y) if kk == k)) is True
    assert A.S["set"]["text"] == "869.61." and not app.JOBS and "Really?" in render("node", cfg, False)
    m.state = "lost"
    render("node", cfg)
    assert tap("node", cfg, A.N_CREATE) is True and not app.JOBS
    assert screens.key("node", "ESC", cfg) == "full" and screens.key("node", "TAB", cfg) == "full" and A.S["set"]["tab"] == 2
    assert screens.key("node", "ESC", cfg) == "full" and A.S["set"] is None
    render("node", cfg)
    assert tap("node", cfg, A.NODE_SET) is False


def test_api(ready):
    assert api("GET", "/api/node")[1]["ok"] is False                    # no connection in this test: a readable answer
    assert request("GET", "/api/node")[0] == 401 and "/api/node" in app.ADMIN_GET
    assert api("POST", "/api/node", {"op": "setting", "key": "name", "value": "x"})[1] == {"ok": False, "msg": "not connected to the node"}
    j = N.to_json(app.M)
    assert [s["value"] for s in j["settings"] if s["key"] == "pin"] == [""] and len(j["groups"]) == 4
