"""Map: positions, loading tiles from a simulated server, the page on the display."""
import asyncio
import math

import M5
import pytest

import app
import app_screens as A
import fake_node
import fake_tiles
import mesh_proto as P
import screens
import tiles
from test_app import api, keys, loaded, render, tap  # noqa: F401

BERLIN = (52520000, 13405000)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(tiles, "SERVER", [False, "127.0.0.1", 1, "/{z}/{y}/{x}.png"])
    tiles.CACHE.clear()
    del tiles._USED[:], tiles._WANT[:]
    tiles.STATE.update(bytes=0, error="")
    A.VIEW.update(z=None, x=0, y=0, sel=None)
    A._POS.update(key=None, ver=0, list=[])


def test_positions():
    for lat, lon in ((52.52, 13.405), (-33.9, 151.2), (0.0, 0.1), (64.1, -21.9)):
        x, y = tiles.project(round(lat * 1e6), round(lon * 1e6))
        assert abs(x / 2 ** 28 - (lon + 180) / 360) < 1e-6
        assert abs(y / 2 ** 28 - (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2) < 1e-6
    assert all(0 <= v < 1 << 28 for p in ((90000000, 180000000), (-90000000, -180000000)) for v in tiles.project(*p))
    assert abs(tiles.km(BERLIN, (48137000, 11575000)) - 504) < 2 and tiles.km(BERLIN, BERLIN) == 0
    a, b = tiles.project(*BERLIN), tiles.project(48137000, 11575000)
    z, x, y = tiles.fit([a, b], 900, 400)
    assert z == 6 and min(a[0], b[0]) < x < max(a[0], b[0]) and abs(a[1] - b[1]) >> 28 - 8 - z <= 400 < abs(a[1] - b[1]) >> 28 - 8 - z - 1
    assert tiles.fit([a], 900, 400) == (13,) + a


def test_position_in_the_protocol():
    n = fake_node.FakeNode()
    assert P.contact(n.contact(0))["pos"] == (52530000, 13380000) and P.contact(n.contact(1))["pos"] is None
    assert P.self_info(n.answer(b"\x01")[0])["pos"] == BERLIN
    n.places[0] = (95000000, 0)
    assert P.contact(n.contact(0))["pos"] is None and P.contact(n.contact(0)[:134] + b"\0\0")["pos"] is None


def run(story, **kw):
    async def main():
        srv = await fake_tiles.start(port=0, **kw)
        tiles.SERVER[2] = srv.port
        t = asyncio.create_task(tiles.task())
        try:
            await story(srv)
        finally:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            srv.server.close()
    asyncio.run(main())


async def until(f, s=4):
    for _ in range(int(s * 100)):
        if f():
            return True
        await asyncio.sleep(0.01)
    return False


def test_loading(monkeypatch):
    monkeypatch.setattr(tiles, "IDLE_MS", 200)
    monkeypatch.setattr(tiles, "RETRY_MS", 100)

    async def story(srv):
        srv.tile = lambda z, x, y: b"\x89PNG" + bytes([x]) * (100 + 9000 * y)
        want = [(5, x, y) for x in range(3) for y in range(3)]
        await asyncio.sleep(0.2)
        assert srv.connections == 0                                 # nothing wanted: no connection
        tiles.want(want)
        assert await until(lambda: not tiles._WANT)
        assert srv.asked == want and srv.connections == 1 and tiles.get((5, 2, 1)) == srv.tile(5, 2, 1)
        tiles.want(want)
        await asyncio.sleep(0.4)
        assert len(srv.asked) == 9                                  # kept in memory, connection closed meanwhile
        srv.close_after = 1
        tiles.want([(6, 1, 1), (6, 1, 2)])
        assert await until(lambda: not tiles._WANT) and srv.connections == 3
        srv.close_after = 0
        srv.status = 404
        tiles.want([(6, 9, 9)])
        assert await until(lambda: not tiles._WANT) and tiles.get((6, 9, 9)) == b"" and not tiles.STATE["error"]
        srv.status = 503
        tiles.want([(6, 8, 8)])
        assert await until(lambda: tiles.STATE["error"]) and tiles.get((6, 8, 8)) is None
        srv.status = 200
        assert await until(lambda: not tiles._WANT) and tiles.get((6, 8, 8)) and not tiles.STATE["error"]
        srv.tile = lambda z, x, y: b"\x89PNG" + bytes(tiles.MAX_TILE)
        tiles.want([(7, 1, 1)])
        assert await until(lambda: "large" in tiles.STATE["error"]) and tiles.get((7, 1, 1)) is None
        srv.delay = 0.3
        srv.tile = lambda z, x, y: fake_tiles.DUMMY
        tiles.want([(8, i, 1) for i in range(9)])
        n = len(srv.asked)
        await until(lambda: len(srv.asked) > n)
        tiles.want(())                                              # page left: at most the running one is finished
        await asyncio.sleep(0.5)
        assert len(srv.asked) == n + 1
    run(story)


def test_memory_is_limited(monkeypatch):
    monkeypatch.setattr(tiles, "KEEP_BYTES", 1000)
    for i in range(5):
        tiles._store((1, i, 0), bytes(300))
        tiles.get((1, 0, 0))
    assert sorted(tiles.CACHE) == [(1, 0, 0), (1, 3, 0), (1, 4, 0)] and tiles.STATE["bytes"] == 900 and len(tiles._USED) == 3


def test_page(loaded):  # noqa: F811
    cfg, m = loaded
    A.on_nav("map")
    tx = render("map", cfg)
    assert A.VIEW["z"] == 11 and "Alice" in tx and "RP-Turm" in tx and "Büro Node" in "".join(tx).replace("Buro", "Büro")
    assert "4 of 5 contacts have sent a position" in tx and any(t.startswith("(c) BKG (20") for t in tx)
    assert len(tiles._WANT) >= 15 and len(set(tiles._WANT)) == len(tiles._WANT)
    z, x, y = tiles._WANT[0]
    assert abs(x - (A.VIEW["x"] >> 28 - z)) <= 1 and abs(y - (A.VIEW["y"] >> 28 - z)) <= 1             # the middle first
    assert render("map", cfg, False) == []
    M5.Lcd.pngs = 0
    tiles._store(tiles._WANT[0], fake_tiles.DUMMY)
    tx = render("map", cfg, False)
    assert M5.Lcd.pngs == 1 and "Alice" in tx                       # only the new tile, then the markers again
    m.contacts_ver += 1                                             # an advert without a change of the position
    assert render("map", cfg, False) == [] and M5.Lcd.pngs == 1
    # tap on a marker
    alice = fake_node.pubkey(0).hex()
    px, py = A._screen_xy(next(p for p in A._positions() if p[0] == alice))
    assert screens.touch("map", px + 5, py - 5, cfg) is True and A.VIEW["sel"] == alice
    assert any("Alice" in t and "Chat" in t and "direct" in t and "2.0 km" in t for t in render("map", cfg, False))
    assert tap("map", cfg, A.M_BTN[4]) == ("goto", "contacts")
    A.on_nav("contacts")
    assert A.S["contact"] == alice and not tiles._WANT and "Message" in render("contacts", cfg)
    A.on_nav("map")
    render("map", cfg)
    # zoom and move
    assert tap("map", cfg, A.M_BTN[0]) is True and A.VIEW["z"] == 12
    before = A.VIEW["x"]
    assert screens.touch("map", 1000, 300, cfg) is True and A.VIEW["x"] > before
    before = A.VIEW["y"]
    assert keys("map", cfg, "DOWN", "LEFT") is True and A.VIEW["y"] > before
    for _ in range(20):
        keys("map", cfg, "+")
        render("map", cfg, False)
    assert A.VIEW["z"] == tiles.MAX_ZOOM and keys("map", cfg, "+") is False
    for _ in range(20):
        keys("map", cfg, "-")
        keys("map", cfg, "UP")
        render("map", cfg, False)
    assert A.VIEW["z"] == tiles.MIN_ZOOM and all(0 <= x < 8 and 0 <= y < 8 for _z, x, y in tiles._WANT)
    assert tap("map", cfg, A.M_BTN[3]) is True
    render("map", cfg, False)
    pts = [A._screen_xy(p) for p in A._positions()]
    assert len(pts) == 5 and all(0 < x < A.M_W and A.TOP < y < A.TOP + A.M_H for x, y in pts)
    assert tap("map", cfg, A.M_BTN[2]) is True and A.VIEW["x"] == tiles.project(*BERLIN)[0]
    tiles.STATE["error"] = "timeout"
    A.VIEW["sel"] = None
    assert "Map not loaded: timeout" in render("map", cfg, False)
    # removed contact
    A.VIEW["sel"] = alice
    del m.contacts[alice]
    render("map", cfg, False)
    assert tap("map", cfg, A.M_BTN[4]) is False


def test_page_without_positions(loaded):  # noqa: F811
    cfg, m = loaded
    m.info["pos"] = None
    for c in m.contacts.values():
        c["pos"] = None
    A.on_nav("map")
    assert any(t.startswith("0 of 5 contacts with position") for t in render("map", cfg)) and A.VIEW["z"] is None
    assert tap("map", cfg, A.M_BTN[2]) is False
    m.info["pos"] = BERLIN
    render("map", cfg, False)
    assert A.VIEW["z"] == 11                                         # the first position is shown at once
    A.VIEW["z"] = None
    m.info.clear()
    m.contacts.clear()
    assert keys("map", cfg, "+") is True and A.VIEW["z"] == 7 and screens.touch("map", 300, 300, cfg) is True
    render("map", cfg, False)
    A.on_nav("clock")
    assert not tiles._WANT


def test_many_contacts(loaded):  # noqa: F811
    cfg, m = loaded
    for i in range(500):
        k = "%064x" % i
        m.contacts[k] = {"key": k, "type": 1 + i % 4, "hops": 1, "name": "Node %d" % i, "seen": i, "mod": 0, "pos": (52400000 + i * 500, 13300000 + i * 400)}
    m.contacts_ver += 1
    A.on_nav("map")
    tx = render("map", cfg)
    names = [t for t in tx if t.startswith("Node ") and t[5:].isdigit()]
    assert len(A._positions()) == A.M_MAX + 1 and 5 < len(names) < 120
    assert "504 of 505 contacts have sent a position" in tx
    assert app.M is m


def test_api_for_the_browser(loaded):  # noqa: F811
    """GET /api/map: positions in degrees, the way with its positions; only for administrators"""
    _cfg, m = loaded[:2]
    st, d = api("GET", "/api/map")
    with_pos = [c for c in m.contacts.values() if c.get("pos")]
    assert st == 200 and d["total"] == len(with_pos) == len(d["contacts"]) and d["all"] == len(m.contacts)
    assert d["me"]["pos"] == [52.52, 13.405] and d["me"]["name"] == m.info["name"]
    alice = next(c for c in d["contacts"] if c[1] == "Alice")
    assert alice[2:5] == [1, 52.53, 13.38] and len(alice) == 8
    assert api("GET", "/api/map?from=%d" % d["total"])[1]["contacts"] == []
    sensor = next(k for k, c in m.contacts.items() if c["name"] == "Wetter Dach")
    w = api("GET", "/api/map?way=" + sensor)[1]
    assert len(w["points"]) == 5 and w["points"][0] == [52.52, 13.405] and [x[1] for x in w["way"]][0]
    assert api("GET", "/api/map?way=" + "ab" * 32)[1] == {"way": [], "points": []}
    assert "/api/map" in app.ADMIN_GET
