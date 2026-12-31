"""Favourites, measured values, statistics of the radio, nodes nearby, rooms and the way of a message."""
import asyncio

import pytest

import app
import app_screens as A
import fake_node
import mesh
import mesh_proto as P
import repeater
import screens
from test_app import api, loaded, render, tap  # noqa: F401 (loaded is a fixture)
from test_mesh import _clock, dm, play, until  # noqa: F401

ALICE, TURM, ROOM, SENSOR = [fake_node.pubkey(i).hex() for i in (0, 2, 3, 4)]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(repeater, "MIN_MS", 400)
    monkeypatch.setattr(repeater, "MAX_MS", 400)
    monkeypatch.setattr(mesh, "NEAR_MS", 600)


def box(label):
    acts = A._contact_actions(app.M.contacts[A.S["contact"]])
    return A.ACTIONS[[a[1] for a in acts].index(label)]


def test_favourites(tmp_path):
    async def story(node, m):
        node.flags[4] = 0x0C                                    # permissions set with the phone app
        assert m.contact_list()[0]["key"] == ALICE and m.contact_list(mesh.FAV) == []
        ver = m.contacts_ver
        assert (await m.set_favourite(SENSOR, True))[0] and node.flags[4] == 0x0D and m.contacts_ver > ver
        assert m.contact_list()[0]["key"] == SENSOR and [c["key"] for c in m.contact_list(mesh.FAV)] == [SENSOR]
        assert len(node.contacts) == 5                          # changed, not added a second time
        assert (await m.set_favourite(SENSOR, False))[0] and node.flags[4] == 0x0C and m.contact_list()[0]["key"] == ALICE
        del node.contacts[4]
        assert await m.set_favourite(SENSOR, True) == (False, "not found on the node")
        for i in (0, 1):
            node.incoming(node.dm(i, "Hallo"))
        assert await until(lambda: dm(0) in m.store.chats and dm(1) in m.store.chats)
        assert m.chat_list()[-2:] == [dm(1), dm(0)]
        await m.set_favourite(ALICE, True)
        assert m.chat_list()[-2:] == [dm(0), dm(1)]
    play(tmp_path, story)


def test_values(tmp_path):
    async def story(node, m):
        ok, text = await m.repeaters.telemetry(SENSOR)
        s = m.repeaters.session(SENSOR)
        assert ok and dict((n, v) for n, v, _c in s["tele"]) == {"Voltage": "3.98 V", "Temperature": "-2.5 \u00b0C", "Humidity": "45.5 %",
                                                                 "Air pressure": "1013.2 hPa", "Position": "52.5200, 13.4050, 34 m"}
        assert (await m.repeaters.telemetry(TURM))[1].startswith("No answer: log in first")
        assert (await m.repeaters.telemetry(dm(1)[2:]))[1].startswith("No answer: out of reach, or not allowed")
        assert not (await m.repeaters.telemetry("ab" * 32))[0]
        assert await until(lambda: m.stats.get("tele")) and m.stats["tele"][0] == ("Voltage", "3.98 V", 1)
    play(tmp_path, story)


def test_strange_values():
    assert P.telemetry(b"") == [] and P.telemetry(b"\x01\x67\x00") == [] and P.telemetry(b"\x01\xfe\x00\x01\x74\x01\x8e") == []
    assert P.telemetry(b"\x01\x74\x01\x8e\0\0\0\0") == [("Voltage", "3.98 V", 1)]


def test_statistics(tmp_path, monkeypatch):
    now = [1_800_000_000]
    monkeypatch.setattr(mesh.ntp_clock, "unix_time", lambda: now[0])

    async def story(node, m):
        assert await until(lambda: m.trend)
        rows = dict(repeater.own_rows(m.stats))
        assert rows["Noise floor"] == "-108 dBm" and rows["Last signal"] == "-87 dBm, SNR 6.5" and rows["Receive errors"] == "14"
        assert m.trend == [[-108, None]]
        now[0] += mesh.STATS_S
        await m.read_stats()
        m._keep_trend()
        assert len(m.trend) == 2 and m.trend[-1][0] == -108 and 0 <= m.trend[-1][1] <= 100
        now[0] += 3 * mesh.STATS_S                               # two values are missing
        await m.read_stats()
        m._keep_trend()
        assert m.trend[2:4] == [None, None] and len(m.trend) == 5
        now[0] += 1000 * mesh.STATS_S
        m._keep_trend()
        assert len(m.trend) == mesh.TREND
    play(tmp_path, story)

    async def old(node, m):
        await asyncio.sleep(0.2)
        assert m.online and m.stats == {} and m.trend == []
    play(tmp_path, old, before=lambda n: setattr(n, "uptime", None))


def test_nearby(tmp_path):
    async def story(node, m):
        job = asyncio.create_task(m.discover())
        await asyncio.sleep(0.05)
        assert not (await m.discover())[0]
        node.push(b"\x8e\x20\xa0\x00\x92\x10" + b"\1\2\3\4" + bytes(32))        # answer to somebody else's search
        assert (await job)[0]
        assert m.near_list() == [(TURM, "RP-Turm", 2, 9.5, -87, 6.25), (fake_node.pubkey(21).hex(), fake_node.pubkey(21).hex()[:12], 2, -7.5, -118, -3.0)]
        node.reach = {}
        r = await m.discover()
        assert not r[0] and "Nobody" in r[1] and not m.near["busy"] and m.near_list() == []
    play(tmp_path, story)


def test_room(tmp_path):
    async def story(node, m):
        R, room = m.repeaters, "d-" + ROOM
        node.room_role = 0
        assert await R.login(ROOM, "raum") == (True, "Logged in, but you can only read here") and "only read" in m.can_write(room)
        node.room_role = 2
        assert await R.login(ROOM, "raum") == (True, "Logged in") and R.session(ROOM)["role"] == "write" and m.can_write(room) == ""
        assert not (await R.command(ROOM, "ver"))[0]
        assert (await R.login(ROOM, "geheim"))[0] and R.session(ROOM)["role"] == "admin" and m.can_write(room) == ""
        assert (await R.status(ROOM))[0] and [r[0] for r in R.rows(ROOM)].count("Messages posted") == 1
    play(tmp_path, story)


def test_full_list(tmp_path):
    async def story(node, m):
        node.push(b"\x90")
        assert await until(lambda: m.full) and "full" in m.notes[-1][1]
        n = len(m.notes)
        node.push(b"\x90")
        await asyncio.sleep(0.1)
        assert len(m.notes) == n
        await m.remove_contact(ALICE)
        assert await until(lambda: not m.full)
    play(tmp_path, story)


def test_way(loaded):  # noqa: F811
    cfg, m = loaded
    w = m.way(SENSOR)
    assert [(h, c and c["name"], s) for h, c, s in w] == [("a2", "RP-Turm", True), ("3f", None, False), ("a3", "Raum Nord", True)]
    m.contacts["a2" + "0" * 62] = dict(m.contacts[TURM], key="a2" + "0" * 62, name="Older", seen=5)
    assert m.way(SENSOR)[0][1]["name"] == "RP-Turm" and A._via(SENSOR) == "RP-Turm? > 3f > Raum Nord"
    assert m.way(ROOM) == [] and A._points(ROOM) == [] and len(A._points(SENSOR)) == 5
    A.S.update(contact=SENSOR)
    assert tap("contacts", cfg, box("On the map")) == ("goto", "map") and A.VIEW["sel"] == SENSOR
    render("map", cfg)
    for p in A._points(SENSOR):
        if p:
            x, y = A._screen_xy((None, None, None) + A.tiles.project(*p))[:2]
            assert 0 <= x < A.M_W and A.TOP <= y < A.TOP + A.M_H


def test_clip():
    r, b = A.M_W - 3, A.TOP + A.M_H - 3
    assert A._clip(10, A.TOP + 10, 50, A.TOP + 50) == (10, A.TOP + 10, 50, A.TOP + 50)
    assert A._clip(-5000, A.TOP + 50, 5000, A.TOP + 50) == (2, A.TOP + 50, r, A.TOP + 50)
    assert A._clip(-50, 0, -10, 900) is None and A._clip(100, -9000, 100, 9000) == (100, A.TOP + 2, 100, b)


def test_contact_pages(loaded):  # noqa: F811
    cfg, m = loaded
    m.contacts[TURM]["flags"] = 1
    A.on_nav("contacts")
    render("contacts", cfg)
    assert tap("contacts", cfg, A._filters()[1]) is True and [c["key"] for c in A._found()] == [TURM]
    assert screens.touch("contacts", 300, A.C_Y + 20, cfg) == "full" and A.S["contact"] == TURM
    tx = render("contacts", cfg)
    assert "Manage" in tx and "Message" not in tx and "VIA" in tx
    assert tap("contacts", cfg, box("Favourite")) is True and len(app.JOBS) == 1
    app.JOBS.pop().close()
    assert tap("contacts", cfg, box("Values")) == "full" and A.S["tele"] and len(app.JOBS) == 1       # asks by itself
    app.JOBS.pop().close()
    s = m.repeaters.session(TURM)
    s.update(tele=[("Temperature", "21.5 \u00b0C", 1), ("Temperature", "4.0 \u00b0C", 2)], tele_at=int(mesh.ntp_clock.unix_time()))
    tx = render("contacts", cfg, False)
    assert "21.5 C" in tx and "Temperature (2)" in tx
    assert screens.key("contacts", "ESC", cfg) == "full" and not A.S["tele"]
    assert tap("contacts", cfg, box("Values")) == "full" and not app.JOBS                            # new enough
    A.S.update(contact=SENSOR, tele=False)
    assert tap("contacts", cfg, box("Manage")) == "full"
    m.repeaters.session(SENSOR)["role"] = "admin"
    assert "Values" in render("contacts", cfg) and "Neighbours" not in render("contacts", cfg)
    A.open_chat("d-" + ROOM)
    assert "Log in" in render("chats", cfg) and tap("chats", cfg, A.QR_BTN) == ("goto", "contacts") and A.S["rep"]
    A.on_nav("contacts")
    assert A.S["rep"] and A.S["contact"] == ROOM
    m.state = "lost"
    A.S.update(rep=None)
    assert tap("contacts", cfg, box("Favourite")) is False and not app.JOBS


def test_radio_page(loaded):  # noqa: F811
    cfg, m = loaded
    A.on_nav("node")
    assert tap("node", cfg, A.NODE_RAD) == "full" and len(app.JOBS) == 1
    assert "Not supported by this firmware" in render("node", cfg) and "Collecting values ..." in render("node", cfg)
    m.trend = [[-108, 1.0], None, [-104, 3.0], [-105, None], [-105, 2.5]]
    m.stats = {"noise": -108, "rssi": -87, "snr": 6.5, "air": 60, "rx_air": 600, "uptime": 6000, "queue": 0}
    tx = render("node", cfg, False)
    assert "-108 dBm" in tx and "-104" in tx and "Collecting values ..." not in tx
    assert tap("node", cfg, A.R_TABS[1][2]) == "full"
    m.near["list"] = {TURM: (2, 9.5, -87, 6.25), "cd" * 32: (2, -7.0, -118, -3.0)}
    assert "RP-Turm" in render("node", cfg)
    assert tap("node", cfg, A.CON_FIND) is True and len(app.JOBS) == 2
    assert screens.touch("node", 100, A.CON_Y + A.SET_ROW + 10, cfg) is True and "not in your contacts" in " ".join(render("node", cfg, False))
    assert screens.touch("node", 100, A.CON_Y + 10, cfg) == ("goto", "contacts") and A.S["contact"] == TURM


def test_api_more(loaded):  # noqa: F811
    cfg, m = loaded
    m.contacts[SENSOR]["flags"] = 1
    assert [c["key"] for c in api("GET", "/api/contacts?type=fav")[1]["contacts"]] == [SENSOR]
    st, d = api("GET", "/api/repeater?key=" + SENSOR)
    assert st == 200 and d["login"] and d["way"][0] == ["a2", "RP-Turm", True]
    assert api("GET", "/api/repeater?key=" + ALICE)[1]["login"] is False and {"flags", "seen", "hops"} <= set(d)
    assert not api("POST", "/api/node", {"op": "rep_login", "key": ALICE, "password": "x"})[1]["ok"]
    for body in ({"op": "values", "key": ALICE}, {"op": "near"}):
        assert api("POST", "/api/node", body)[1]["ok"] and len(app.JOBS) == 1
        app.JOBS.pop().close()
    assert not api("POST", "/api/node", {"op": "favourite", "key": "ab" * 32, "on": True})[1]["ok"]
    st, d = api("GET", "/api/radio")
    assert st == 200 and d["online"] and d["near"] == {"busy": False, "at": 0, "list": []} and "/api/radio" in app.ADMIN_GET
