"""Reading the QR code of a channel, with a simulated camera."""
import asyncio
import time

import M5
import pytest

import app
import app_screens as A
import mesh_proto as P
import qr
import scanner
from fake_camera import Camera
from helpers import request
from test_app import api, cid, keys, loaded, render, tap  # noqa: F401

KEY = bytes(range(16))


def test_link():
    for name in ("Familie", "Küche & Bad+", "100% =?", "#test", "👍 a"):
        assert P.parse_link(P.channel_link(name, KEY)) == (0, name, KEY)
    assert P.parse_link(" MESHCORE://channel/add/?secret=" + KEY.hex().upper() + "&region_scope=de&name=Mein+Kanal ") == (0, "Mein Kanal", KEY)
    assert P.parse_link("meshcore://channel/add?name=a%0Ab%zz&secret=" + KEY.hex())[1].endswith("%zz")
    _, name, _ = P.parse_link("meshcore://channel/add?name=" + "%C3%A4" * 40 + "&secret=" + KEY.hex())
    assert name == "ä" * 15                                         # 31 bytes, no half character
    for bad in ("", "https://example.org/?name=a&secret=" + KEY.hex(), "meshcore://", "meshcore://contact/add?name=a&public_key=00",
                "meshcore://channel/add", "meshcore://channel/add?name=a", "meshcore://channel/add?name=a&secret=00",
                "meshcore://channel/add?name=a&secret=" + "zz" * 16, "meshcore://channel/add?name=%00&secret=" + KEY.hex(),
                "meshcore://channel/add?name=%FF%&secret="):
        with pytest.raises(ValueError):
            P.parse_link(bad)


@pytest.fixture
def cam(monkeypatch):
    def make(*texts, **k):
        c = Camera(texts, **k)
        monkeypatch.setattr(scanner, "camera", c)
        return c
    yield make
    assert not scanner._ON[0]


def open_scan(cfg):
    A.on_nav("chats")
    A.start_new()
    assert "Scan a QR code" in render("chats", cfg)
    assert tap("chats", cfg, A.N_SCAN) == "full" and A.S["scan"]["state"] == "run" and len(app.JOBS) == 1
    return render("chats", cfg)


def test_found_and_added(loaded, cam, monkeypatch):  # noqa: F811
    cfg, m = loaded
    c = cam(None, UnicodeError(), "https://example.org", P.channel_link("Grün", KEY))
    assert "Scan a QR code" in open_scan(cfg)
    asyncio.run(app.JOBS.pop())
    s = A.S["scan"]
    assert (s["state"], s["name"], s["key"]) == ("found", "Grün", KEY) and not c.on and c.starts == 1
    tx = render("chats", cfg, False)
    assert "Channel found" in tx and "Add channel" in tx and any(KEY.hex()[:8] in t for t in tx) and not any(KEY.hex() in t for t in tx)
    asked = []

    async def create(name, key_hex="", private=False):
        asked.append((name, key_hex))
        m.created = cid(m, "Familie") if len(asked) > 1 else None
        return len(asked) > 1, "This channel already exists"
    monkeypatch.setattr(m, "create_channel", create)
    assert not app.JOBS                                             # nothing is added without a tap
    assert tap("chats", cfg, A.SCAN_ADD) is True and len(app.JOBS) == 1
    assert tap("chats", cfg, A.SCAN_ADD) is False and len(app.JOBS) == 1
    asyncio.run(app.JOBS.pop())
    assert "This channel already exists" in render("chats", cfg, False) and A.S["scan"]
    assert keys("chats", cfg, "ENTER") is True
    asyncio.run(app.JOBS.pop())
    assert asked == [("Grün", KEY.hex())] * 2 and A.S["scan"] is None and A.S["new"] is None and A.S["chat"] == m.created


def test_other_code_goes_on_and_leaving_switches_off(loaded, cam):  # noqa: F811
    cfg, m = loaded
    c = cam("https://example.org")

    async def story(leave):
        open_scan(cfg)
        shown = M5.Lcd.shown
        t = asyncio.create_task(app.JOBS.pop())
        await asyncio.sleep(0.15)
        assert c.on and M5.Lcd.shown > shown and "This is no channel or contact of MeshCore" in render("chats", cfg, False)
        A.DRAWN.clear()                                             # page is just being drawn: no picture, but the scan goes on
        shown = M5.Lcd.shown
        await asyncio.sleep(0.1)
        assert c.on and M5.Lcd.shown == shown
        render("chats", cfg)
        await asyncio.sleep(0.1)
        assert M5.Lcd.shown > shown
        leave()
        shown = M5.Lcd.shown
        await asyncio.wait_for(t, 1)
        assert not c.on and M5.Lcd.shown == shown and A.S["scan"] is None
    asyncio.run(story(lambda: A.on_nav("clock")))
    asyncio.run(story(lambda: keys("chats", cfg, "ESC")))

    async def quickly():
        open_scan(cfg)
        first = asyncio.create_task(app.JOBS.pop())
        await asyncio.sleep(0.05)
        A._key_scan("ESC")
        A.start_scan()                                              # must wait until the camera is off (the simulated one checks it)
        second = asyncio.create_task(app.JOBS.pop())
        await asyncio.sleep(0.2)
        assert first.done() and c.on
        A.on_nav("clock")
        await asyncio.wait_for(second, 1)
        assert not c.on
    asyncio.run(quickly())


def test_picture_keeps_running_between_slow_searches(monkeypatch):
    """A search of 60 ms must not slow down every picture; large pictures are searched as well."""
    searched, shown = [], []

    class Slow(Camera):
        def snapshot(self, into=None):
            im = Camera.snapshot(self, into)
            if into is None:
                def find():
                    searched.append(im.size)
                    time.sleep(0.06)
                    return []
                im.find_qrcodes = find
            return im

    class Lcd:
        def show(self, im, *_a):
            assert im.size == Camera.FRAME_QVGA
            shown.append(1)
    monkeypatch.setattr(scanner, "camera", Slow([None]))
    monkeypatch.setattr(scanner, "PAUSE_LARGE_MS", 300)
    end = time.monotonic() + 1.5
    assert asyncio.run(scanner.scan(Lcd(), lambda: (0, 0), lambda: time.monotonic() < end, lambda: True, lambda t: False)) == ""
    assert 2 <= searched.count(Camera.FRAME_VGA) <= 4 and searched.count(Camera.FRAME_QVGA) >= 3
    assert len(shown) >= 3 * len(searched)


def test_ends_by_itself_or_with_an_error(loaded, cam, monkeypatch):  # noqa: F811
    cfg, m = loaded
    monkeypatch.setattr(scanner, "MAX_MS", 60)
    c = cam(None)
    open_scan(cfg)
    asyncio.run(app.JOBS.pop())
    assert not c.on and A.S["scan"]["state"] == "end" and "Switched off after 2 minutes" in render("chats", cfg, False)
    cam(None, broken=True)
    assert tap("chats", cfg, A.SCAN_AGAIN) == "full"
    asyncio.run(app.JOBS.pop())
    assert any("camera does not work" in t for t in render("chats", cfg, False))
    monkeypatch.setattr(scanner, "camera", None)
    A.on_nav("chats")
    A.start_new()
    render("chats", cfg)
    tap("chats", cfg, A.N_SCAN)
    assert A.S["scan"] is None and not app.JOBS


def test_delete_in_the_conversation(loaded, monkeypatch):  # noqa: F811
    cfg, m = loaded
    c = cid(m, "Familie")
    done = []

    async def delete(slot):
        done.append(slot)
        return len(done) > 1, "The channel has changed on the node, please check again"
    monkeypatch.setattr(m, "delete_channel", delete)
    A.open_chat(c)
    A.S["sure"] = None
    assert "Delete" in render("chats", cfg)
    assert tap("chats", cfg, A.DEL_BTN) is True and not app.JOBS       # the first tap only asks
    assert "Really?" in render("chats", cfg, False)
    A.open_chat(cid(m, "#test"))
    assert tap("chats", cfg, A.DEL_BTN) is True and not app.JOBS       # asked for another channel: asks again
    A.open_chat(c)
    tap("chats", cfg, A.DEL_BTN)
    assert tap("chats", cfg, A.DEL_BTN) is True
    asyncio.run(app.JOBS.pop())
    assert A.S["chat"] == c and any("has changed" in t for t in render("chats", cfg))
    tap("chats", cfg, A.DEL_BTN)
    tap("chats", cfg, A.DEL_BTN)
    asyncio.run(app.JOBS.pop())
    assert done == [m.slot_of(c)] * 2 and A.S["chat"] is None
    A.open_chat(c)
    m.state = "lost"
    assert tap("chats", cfg, A.DEL_BTN) is False
    A.open_chat("d-" + "0" * 64)
    assert "Delete" not in render("chats", cfg)


PUB = bytes(range(32))


def test_contact_link():
    for name in ("Jörg Süd 🚲", "a&b=c", "🚲" * 7):
        link = P.contact_link(name, PUB.hex(), 3)
        assert P.parse_link(link) == (3, name, PUB) and len(link) <= qr.MAX_BYTES and len(qr.rows(link.encode())) <= 57
    longest = P.contact_link("ä" * 15 + "%", PUB.hex())
    assert len(longest) == 204 and len(qr.rows(longest.encode())) == 57
    assert P.parse_link("meshcore://contact/add?name=Example+Contact&public_key=" + PUB.hex()) == (1, "Example Contact", PUB)
    for bad in ("name=a&type=1", "name=a&public_key=" + PUB.hex()[2:], "name=a&type=9&public_key=" + PUB.hex(),
                "name=a&type=0&public_key=" + PUB.hex(), "name=a&type=x&public_key=" + PUB.hex(), "public_key=" + PUB.hex()):
        with pytest.raises(ValueError):
            P.parse_link("meshcore://contact/add?" + bad)


def test_contact_by_qr_code(loaded, cam, monkeypatch):  # noqa: F811
    cfg, m = loaded
    cam(P.channel_link("Grün", KEY), P.contact_link("Jürgen", PUB.hex(), 1))
    A.on_nav("contacts")
    tx = render("contacts", cfg)
    assert "+ Contact" in tx and "My QR" in tx
    assert tap("contacts", cfg, A.C_ADD) == "full" and A.S["scan"]["what"] == "contact"
    assert any("code of the contact" in t for t in render("contacts", cfg))
    seen, real = [], A._refresh
    monkeypatch.setattr(A, "_refresh", lambda ms=0: (seen.append(A.S["scan"] and A.S["scan"]["text"]), real(ms)))
    asyncio.run(app.JOBS.pop())
    assert "This is a channel: please add it on the page Chats" in seen
    assert "Chat found" in render("contacts", cfg, False) and "Add contact" in M5.Lcd.texts
    asked = []

    async def add(kind, name, key):
        asked.append((kind, name, key))
        if len(asked) > 1:
            m.contacts[key] = {"key": key, "type": kind, "hops": None, "name": name, "seen": 0, "mod": 0}
        return len(asked) > 1, "This contact already exists"
    monkeypatch.setattr(m, "add_contact", add)
    assert tap("contacts", cfg, A.SCAN_ADD) is True
    asyncio.run(app.JOBS.pop())
    assert "This contact already exists" in render("contacts", cfg, False)
    assert keys("contacts", cfg, "ENTER") is True
    asyncio.run(app.JOBS.pop())
    assert asked == [(1, "Jürgen", PUB.hex())] * 2 and A.S["scan"] is None and A.S["contact"] == PUB.hex()
    assert "never" in " ".join(render("contacts", cfg))
    assert keys("contacts", cfg, "ESC") == "full" and A.S["contact"] is None
    tap("contacts", cfg, A.C_ADD)
    app.JOBS.pop().close()
    assert keys("contacts", cfg, "ESC") == "full" and A.S["scan"] is None


def test_own_contact(loaded):  # noqa: F811
    cfg, m = loaded
    A.on_nav("contacts")
    render("contacts", cfg)
    assert tap("contacts", cfg, A.C_ME) == "full"
    tx = render("contacts", cfg)
    assert "Public key" in tx and m.info["key"][:16] in tx and m.info["key"][48:] in tx and render("contacts", cfg, False) == []
    assert P.parse_link(m.own_link()) == (1, "Büro Node", bytes.fromhex(m.info["key"]))
    assert tap("contacts", cfg, A.SHARE_BACK) == "full" and A.S["share"] is None
    st, d = api("POST", "/api/node", {"op": "contact_share"})
    assert d["ok"] and d["text"] == m.own_link() and d["name"] == "Büro Node" and len(d["qr"]) >= 45
    assert request("POST", "/api/node", "", {"op": "contact_share"})[0] == 401
    for link, why in (("x", "no channel or contact"), (P.channel_link("a", KEY), "not a contact"), (m.own_link(), "own node")):
        d = api("POST", "/api/node", {"op": "contact_add", "link": link})[1]
        assert not d["ok"] and why in d["msg"]
    A.S["share"] = "me"
    m.info.clear()                                                  # after a restart without the node
    assert any("not connected" in t for t in render("contacts", cfg))
    A.on_nav("contacts")
    render("contacts", cfg)
    assert tap("contacts", cfg, A.C_ME) is False
    assert not api("POST", "/api/node", {"op": "contact_share"})[1]["ok"]
