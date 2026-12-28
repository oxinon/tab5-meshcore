"""Node at the USB-A socket: connection, unplugging, wrong devices, and who may use the socket."""
import asyncio

import pytest

import app
import fake_node
import fake_serial
import httpc
import mesh
import mesh_link
import usb_keyboard
import usb_port
from test_mesh import chat, until


@pytest.fixture
def usb(monkeypatch):
    u = fake_serial.Usb()
    monkeypatch.setattr(usb_port, "usbhost", u)
    monkeypatch.setattr(usb_port, "_port", None)
    monkeypatch.setattr(usb_port, "NODE", [False])
    monkeypatch.setattr(usb_keyboard, "usbhost", u)
    monkeypatch.setattr(usb_keyboard, "START_MS", 0)
    monkeypatch.setattr(mesh_link, "USB_WAIT_MS", 300)
    yield u
    usb_port.release()
    usb_keyboard.STATE.update(device="", text="not connected")


def play(tmp_path, story):
    async def main():
        node = await fake_node.FakeNode().start()
        m = mesh.Mesh(str(tmp_path / "messages.jsonl"))
        m.configure(mesh.USB, 0)
        tasks = [asyncio.create_task(x) for x in (usb_keyboard.task(), m.run(), m.keep())]
        try:
            await story(node, m)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await node.stop()
    asyncio.run(main())


def test_connect_unplug_and_switch_back(tmp_path, usb, monkeypatch):
    monkeypatch.setattr(httpc, "LAST_OK", [-5])
    async def story(node, m):
        assert await until(lambda: m.state == "lost") and "nothing found" in m.text
        seen = []
        m.on_change = lambda: seen.append(m.state)
        await asyncio.sleep(1.5)
        assert "connecting" not in seen                         # no flicker while nothing is plugged in
        usb.port = node.port
        assert await until(lambda: m.online), (m.state, m.text)
        assert (await m.send(chat(m, "#test"), "Hallo über USB " + "x" * 80))[0] and "über USB" in node.sent[-1][-1]
        assert usb_keyboard.STATE["text"].startswith("off") and httpc.LAST_OK == [-5]
        power = usb.opened
        for n in range(4):                                      # pulled out several times: never "another client"
            usb.port = 0
            assert await until(lambda: m.state == "lost")
            usb.port = node.port
            m.reconnect()
            assert await until(lambda: m.online)
        assert usb.opened == power                              # the power of the socket stayed on
        m.configure("127.0.0.1", node.port)
        assert await until(lambda: m.online and usb.log[-1] == "HIDHost") and usb_keyboard.STATE["text"] == "not connected"
        m.configure(mesh.USB, 0)
        assert await until(lambda: m.online and usb.log[-1] == "SerialHost")
    play(tmp_path, story)


def test_mute_node_gets_a_new_start(tmp_path, usb, monkeypatch):
    """Seen on the device: after a restart of the Tab5 the node was there but did not answer until its power was switched off."""
    ask, pause = mesh.Mesh._request, mesh.Mesh._pause
    monkeypatch.setattr(mesh.Mesh, "_request", lambda self, data, want, timeout_ms=5000, item=None: ask(self, data, want, 300, item))
    monkeypatch.setattr(mesh.Mesh, "_pause", lambda self, s: pause(self, 0.05))

    async def story(node, m):
        node.mute.add("all")
        usb.port = node.port
        assert await until(lambda: usb.log.count("SerialHost") == 2)
        assert "HIDHost" not in usb.log[usb.log.index("SerialHost"):]       # the keyboard did not take the socket meanwhile
        node.mute.clear()
        assert await until(lambda: m.online)
        power = usb.opened
        await asyncio.sleep(0.5)
        assert usb.opened == power
    play(tmp_path, story)


def test_wrong_device_and_old_firmware(tmp_path, usb):
    async def story(node, m):
        usb.device, usb.port = (0x0781, 0x5581, False), node.port
        assert await until(lambda: "not a node" in m.text)
        del usb.SerialHost
        usb_port.release()
        assert await until(lambda: "bms6" in m.text)
    play(tmp_path, story)


def test_settings():
    c = {"app": {"node": app.check_node({"via": "usb"})}}
    assert c["app"]["node"] == {"host": "", "port": 5000, "via": "usb"} and app.node_address(c) == "USB socket"
    assert app.check_node({"host": "1.2.3.4"})["via"] == "lan"
    with pytest.raises(ValueError):
        app.check_node({"via": "bluetooth"})
