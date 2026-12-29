"""Node over Bluetooth: search, pairing with the PIN, connection, settings, page on the display."""
import asyncio
import json

import pytest

import app
import app_screens as A
import ble_port
import fake_bluetooth
import fake_node
import hal
import httpc
import mesh
from helpers import request
from test_app import api, key, loaded, render, tap  # noqa: F401 (loaded is a fixture)
from test_mesh import chat, until

ADDR = "01:02:03:04:05:06"


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(ble_port, "_S", {"ble": None, "node": None, "seen": None, "done": False, "broken": False, "wanted": False})
    monkeypatch.setattr(ble_port, "LOCK", asyncio.Lock())
    monkeypatch.setattr(hal, "firmware_name", lambda: "M5STACK Tab5 BMS7 with ESP32P4")
    pause = mesh.Mesh._pause
    monkeypatch.setattr(mesh.Mesh, "_pause", lambda self, s: pause(self, min(s, 0.1)))


def play(tmp_path, monkeypatch, story, pin="246813"):
    async def main():
        node = await fake_node.FakeNode().start()
        air = fake_bluetooth.Air(node.port)
        monkeypatch.setattr(ble_port, "bluetooth", air)
        m = mesh.Mesh(str(tmp_path / "messages.jsonl"))
        m.configure(mesh.BT, (0, ADDR, pin))
        tasks = [asyncio.create_task(x) for x in (m.run(), m.keep())]
        try:
            await story(node, air, m)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await node.stop()
    asyncio.run(main())


def test_firmware():
    for name, ok in (("M5STACK Tab5 BMS7 with ESP32P4", True), ("Tab5 BMS12", True), ("Tab5 BMS6 x", False), ("M5STACK Tab5", False), ("PC", False), ("BMS", False)):
        assert ble_port.firmware_ok(name) is ok


def test_messages_over_bluetooth(tmp_path, fresh, monkeypatch):
    monkeypatch.setattr(httpc, "LAST_OK", [-5])

    async def story(node, air, m):
        assert await until(lambda: m.online), (m.state, m.text)
        assert ble_port.state() == "on"
        assert m.info["name"] == "Büro Node" and len(m.contacts) == 5 and len(m.channels) == 3
        assert (await m.send(chat(m, "#test"), "Hallo über Bluetooth " + "x" * 90))[0] and "über Bluetooth" in node.sent[-1][-1]
        node.incoming(node.channel(1, "Bob: hier"))
        assert await until(lambda: m.store.chats[chat(m, "#test")]["msgs"][-1]["text"].endswith("hier"))
        assert httpc.LAST_OK == [-5]                            # no sign of life for the network
        # out of reach and back: the same keys, no PIN, never "another client"
        air.lose()
        assert await until(lambda: m.state == "lost")
        await asyncio.sleep(0.3)
        assert "not found" in m.text
        air.reach = True
        assert await until(lambda: m.online) and air.asked == 1
        for _ in range(4):
            node.kick()
            assert await until(lambda: m.state == "lost")
            assert await until(lambda: m.online)
        hal.before_reset()                                      # switched off before a restart
        assert air.log[-1] == "off" and await until(lambda: m.online)
        m.reconnect()                                           # by the user: the old connection is ended first
        assert await until(lambda: m.state != "online") and await until(lambda: m.online)
        # back to the network
        m.configure("127.0.0.1", node.port)
        assert await until(lambda: m.online and air.log[-1] == "off")
    play(tmp_path, monkeypatch, story)


def test_wrong_pin(tmp_path, fresh, monkeypatch):
    async def story(node, air, m):
        assert await until(lambda: "is the PIN right" in m.text), m.text
        m.configure(mesh.BT, (0, ADDR, "246813"))
        assert await until(lambda: m.online), m.text
        air.keys = False                                        # the node has forgotten the pairing
        n = air.asked
        node.kick()
        assert await until(lambda: m.online and air.asked > n)
    play(tmp_path, monkeypatch, story, pin="999999")


def test_search_and_old_chip(tmp_path, fresh, monkeypatch):
    async def story(node, air, m):
        assert await until(lambda: m.online)
        assert await ble_port.scan(100) == [] and m.online      # connected: not visible, and the connection stays
        m.configure("127.0.0.1", node.port)
        assert await until(lambda: m.online and air.log[-1] == "off")
        n = await ble_port.scan(100)
        assert [(x["addr"], x["name"], x["rssi"]) for x in n] == [(ADDR, b"MeshCore-Test", -58)]
        assert air.log[-1] == "off" and m.online
        air.refuse_on = True
        for _ in range(2):
            with pytest.raises(ble_port.BleError, match="radio chip"):
                await ble_port.scan(100)
        monkeypatch.setattr(hal, "firmware_name", lambda: "Tab5 BMS6")
        with pytest.raises(ble_port.BleError, match="bms7"):
            await ble_port.scan(100)
    play(tmp_path, monkeypatch, story)


def test_settings(loaded):  # noqa: F811
    cfg, m = loaded
    bt = {"via": "bt", "bt_addr": ADDR.lower(), "bt_type": 1, "bt_name": "MeshCore-Büro", "bt_pin": "246813"}
    for bad in ({"via": "bt"}, dict(bt, bt_pin="12"), dict(bt, bt_pin="12345x"), dict(bt, bt_addr="01:02"), dict(bt, bt_addr="0g:02:03:04:05:06"),
                dict(bt, bt_type=2), dict(bt, bt_type=[1]), {"via": "x"}):
        assert api("POST", "/api/app", {"node": bad})[0] == 400, bad
    st, d = api("POST", "/api/app", {"node": bt})
    assert st == 200 and d["node"]["bt_pin_set"] is True and d["node"]["bt_addr"] == ADDR and d["bt"] is False
    assert m._target == (mesh.BT, (1, ADDR, "246813")) and app.node_address(cfg) == "Bluetooth, MeshCore-Büro"
    # the PIN never leaves the device, and stays when it is not sent
    for path in ("/api/app", "/api/config", "/api/mesh"):
        assert "246813" not in json.dumps(api("GET", path)[1]), path
    assert "246813" not in request("GET", "/api/data")[2].decode()
    api("POST", "/api/app", {"node": {"host": "1.2.3.4", "via": "lan"}})
    n = cfg["app"]["node"]
    assert (n["host"], n["via"], n["bt_addr"], n["bt_pin"], n["bt_type"]) == ("1.2.3.4", "lan", ADDR, "246813", 1)
    api("POST", "/api/app", {"node": dict(bt, bt_pin="")})
    assert cfg["app"]["node"]["bt_pin"] == "246813"
    assert api("POST", "/api/app", {"node": dict(bt, bt_addr="0A:02:03:04:05:06", bt_pin="")})[0] == 400        # another node, another PIN
    assert api("POST", "/api/config", api("GET", "/api/config")[1])[0] == 200 and cfg["app"]["node"]["bt_pin"] == "246813"
    assert api("POST", "/api/node", {"op": "bt_scan"})[1] == {"ok": False, "msg": "Bluetooth needs the Tab5 firmware bms7 or later"}


def test_page_on_the_display(loaded, monkeypatch):  # noqa: F811
    cfg, m = loaded

    async def found():
        return [{"addr": ADDR, "type": 0, "name": "MeshCore-Büro", "rssi": -58}], ""
    monkeypatch.setattr(app, "bt_scan", found)
    A.on_nav("node")
    render("node", cfg)
    assert tap("node", cfg, A.NODE_CON) == "full"
    out = " ".join(str(x) for x in render("node", cfg))
    assert "Bluetooth" in out and "USB socket" in out
    tap("node", cfg, A.CON_KINDS[0])
    assert "address" in A.S["con"]["note"][0] and cfg["app"]["node"]["via"] == "lan"
    tap("node", cfg, A.CON_KINDS[2])                            # no node stored yet: searches
    assert "Searching" in " ".join(str(x) for x in render("node", cfg, False))
    asyncio.run(app.JOBS.pop())
    assert "-58 dBm" in " ".join(str(x) for x in render("node", cfg, False))
    assert tap("node", cfg, (16, A.CON_Y, 400, 60)) == "full" and A.S["con"]["pick"]
    render("node", cfg)
    for k in "2468":
        key(cfg, k, "node")
    key(cfg, "DONE", "node")
    assert A.S["con"]["note"][0] == "The PIN of the node has 6 digits" and cfg["app"]["node"]["via"] == "lan"
    render("node", cfg, False)
    for k in "13":
        A.key("node", k)
    assert A.key("node", "ENTER") == "full" and A.S["con"] is None
    assert cfg["app"]["node"]["via"] == "bt" and m._target == (mesh.BT, (0, ADDR, "246813"))
    # again: the stored node is in the list, its PIN need not be entered
    tap("node", cfg, A.NODE_CON)
    assert "stored" in " ".join(str(x) for x in render("node", cfg))
    tap("node", cfg, A.CON_KINDS[1])
    assert cfg["app"]["node"]["via"] == "usb"
    tap("node", cfg, (16, A.CON_Y, 400, 60))
    assert "Empty: the stored PIN." in " ".join(str(x) for x in render("node", cfg))
    assert A.key("node", "ENTER") == "full" and cfg["app"]["node"]["via"] == "bt" and cfg["app"]["node"]["bt_pin"] == "246813"


def test_state_for_the_status_bar(fresh):
    assert ble_port.state() == "off"
    ble_port._S["wanted"] = True
    assert ble_port.state() == "wait"
    n = ble_port._S["node"] = ble_port.Node(None)
    assert ble_port.state() == "wait"
    n.secure = True
    assert ble_port.state() == "on"
    n.lost = True
    assert ble_port.state() == "wait"
