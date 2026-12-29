"""Own position: GPS receiver of the node, map, position in messages."""
import pytest

import app
import app_screens as A
import fake_node
import mesh
import mesh_proto as P
import node_settings as N
from test_app import api, loaded, render  # noqa: F401
from test_mesh import _clock, chat, dm, play, texts, until  # noqa: F401

PLACE = " (52.52000, 13.40500)"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(mesh, "HEARTBEAT_S", 0.2)


def test_position_follows_the_receiver(tmp_path):
    async def story(node, m):
        assert m.gps == "off" and m.info["pos"] == node.pos
        n = [c[0] for c in node.commands].count(1)
        assert await until(lambda: [c[0] for c in node.commands].count(20) > 3)
        assert [c[0] for c in node.commands].count(1) == n                 # switched off: not asked
        assert (await N.change(m, "gps", 1))[0] and m.gps == "search"
        assert not await until(lambda: m.gps != "search", 0.8)              # no satellites
        node.sky = (48137000, 11575000, 51900)
        assert await until(lambda: m.gps == "fix") and await until(lambda: m.info["pos"] == (48137000, 11575000))
        assert await until(lambda: ("Position", "48.1370, 11.5750, 519 m", 1) in m.stats.get("tele", ()))
        node.sky = (48137050, 11575040, 51900)                              # wavering
        assert not await until(lambda: m.info["pos"] != (48137000, 11575000), 0.7)
        node.sky = (48138000, 11575040, 51900)
        assert await until(lambda: m.info["pos"] == (48138000, 11575040))
        assert (await N.change(m, "gps", 0))[0] and m.gps == "off"
    play(tmp_path, story)


def test_node_without_receiver(tmp_path):
    async def story(node, m):
        assert m.gps is None and m.info["pos"]
        m.pos_msg = 2
        assert m.place(chat(m, "#test")) == PLACE                           # typed in by hand

    def before(node):
        node.vars = {}
    play(tmp_path, story, before)


def test_position_in_messages(tmp_path):
    async def story(node, m):
        c, alice, room = chat(m, "#test"), dm(0), dm(3)
        assert [m.place(x) for x in (c, alice, room)] == ["", "", ""]       # off at first
        assert (await m.send(alice, "a"))[0] and node.sent[-1][2] == "a"
        assert (await N.change(m, "pos_msg", 1)) == (True, "Saved on the Tab5")
        assert [m.place(x) for x in (c, alice, room)] == ["", PLACE, ""]
        assert (await m.send(alice, "b"))[0] and node.sent[-1][2] == "b" + PLACE and texts(m, alice)[-1] == "b" + PLACE
        assert (await m.send(c, "c"))[0] and node.sent[-1][2] == "c"
        assert (await N.change(m, "pos_msg", 2))[0] and [m.place(x) for x in (c, room)] == [PLACE, PLACE]
        # the longest message still fits, one byte more is refused
        n = m.max_bytes(c)
        assert (await m.send(c, "x" * n))[0] and len(("Büro Node: " + node.sent[-1][2]).encode()) == P.MAX_TEXT
        assert (await m.send(c, "x" * (n + 1))) == (False, "The message is too long")
        # sent again: not added twice
        node.ack_after = None
        assert (await m.send(alice, "y" * m.max_bytes(alice)))[0]
        msg = m.store.chats[alice]["msgs"][-1]
        msg["status"] = "unconfirmed"
        assert (await m.resend(alice, msg["id"]))[0] and node.sent[-1][2].count("52.52") == 1 and len(node.sent[-1][2]) == P.MAX_TEXT
        # the receiver is searching: the old position of the node is not sent
        assert (await N.change(m, "gps", 1))[0] and m.place(alice) == ""
        node.pos = (0, 0)
        assert (await N.change(m, "gps", 0))[0] and m.info["pos"] is None and m.place(alice) == ""
        assert not (await N.change(m, "pos_msg", 3))[0] and m.pos_msg == 2
    play(tmp_path, story)


def test_saved_and_shown(loaded):  # noqa: F811
    cfg, m = loaded
    assert m.on_setting(1) == "" and cfg["app"]["chat"]["position"] == 1 and m.pos_msg == 1
    assert api("GET", "/api/app")[1]["chat"]["position"] == 1
    for bad in (3, True, "x", None):
        with pytest.raises(ValueError):
            app.store({"chat": {"position": bad}})
    assert app.store({"chat": {"days": 30}}) == "" and m.pos_msg == 1        # other settings leave it alone
    alice = "d-" + fake_node.pubkey(0).hex()
    assert api("GET", "/api/chat?id=" + alice)[1]["place"] is True
    A.open_chat(alice)
    assert any("with your position" in t for t in render("chats", cfg))
    A.on_nav("map")
    for v, fix, text in (("0", False, ""), ("1", False, "GPS is searching"), ("1", True, "own position by GPS")):
        m.extra, m._fix = {"vars": {"gps": v}}, fix
        A.VIEW["sel"] = None
        render("map", cfg)
        assert text in A._map_info()
        A.VIEW["sel"] = m.info["key"]
        assert any("this node" in t and text in t for t in render("map", cfg))
    A.VIEW["sel"] = None
    m.info["pos"], m.extra = None, {}
    render("map", cfg)
    assert "own position unknown" in A._map_info()
    assert m.on_setting(0) == ""
