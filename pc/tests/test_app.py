"""Display pages (touch, keyboard) and API of the application, with the state of a loaded node but without a network."""
import json
import struct
import time

import M5
import pytest

import app
import app_screens as A
import display as disp
import fake_node
import keyboard
import mesh_proto as P
import mesh_store
import screens
from conftest import session_cookie
from helpers import request


class D(disp.Display):
    raise_errors = True


@pytest.fixture
def loaded(demo, monkeypatch):
    """Messenger filled like after a session with the simulated node."""
    cfg, saved = demo
    node = fake_node.FakeNode()
    fake_node.demo_messages(node)
    m = app.M
    m.info.update(P.self_info(node.answer(b"\x01")[0]))
    m.info.update(P.device_info(node.answer(b"\x16\x03")[0]))
    m.battery = (3.98, 76)
    for i, (n, k) in node.channels.items():
        m.channels[i] = {"name": n, "key": k, "chat": mesh_store.channel_chat(n, k)}
    for i in node.contacts:
        c = P.contact(node.contact(i))
        m.contacts[c["key"]] = c
    m.state, m.text = "online", "Connected"
    for f in node.queue:
        m._received(P.message(f))
    A.DRAFTS.clear()
    A.on_nav("chats")
    A.S["c_type"] = 0
    A.DRAWN.clear()
    del app.JOBS[:]
    yield cfg, m
    for j in app.JOBS:
        j.close()
    del app.JOBS[:]


def render(name, cfg, full=True):
    M5.Lcd.texts = []
    screens.draw_screen(D(), name, cfg, full)
    return list(M5.Lcd.texts)


def tap(name, cfg, box):
    x, y, w, h = box
    return screens.touch(name, x + w // 2, y + h // 2, cfg)


def key(cfg, k, name="chats"):
    box = next(b for kk, _l, b in A.KB.keys(A.KB_Y) if kk == k)
    return tap(name, cfg, box)


def cid(m, name):
    return next(c["chat"] for c in m.channels.values() if c["name"] == name)


def test_list_open_write_send(loaded):
    cfg, m = loaded
    tx = render("chats", cfg)
    assert "Public" in tx and "#test" in tx and "Alice" in tx and app.bar_note() == "7 new"
    assert render("chats", cfg, False) == []                                    # nothing changed: nothing drawn
    assert screens.touch("chats", 200, A.CH_BOX[0][1] + 82, cfg) == "full"      # first row = Public
    assert A.S["chat"] == cid(m, "Public") and m.unread()[0] == 5
    tx = render("chats", cfg)
    assert any("Moin zusammen" in t for t in tx) and "Tap here to write" in tx
    assert screens.touch("chats", 300, A._input_y() + 20, cfg) and A.S["typing"]
    render("chats", cfg, False)
    for k in ("g", "r", "ü", "SIGNS", "1", "SIGNS", " ", "x", "y", "WORD", "o", "p", "DEL"):
        assert key(cfg, k) is True
        assert len(render("chats", cfg, False)) < 60
    assert A.DRAFTS[A.S["chat"]] == "Grü1 o"
    assert key(cfg, "DONE") is True and len(app.JOBS) == 1 and A.S["chat"] not in A.DRAFTS
    assert tap("chats", cfg, A.BACK) == "full" and A.S["chat"] is None


def test_every_key_can_be_hit():
    kb = keyboard.Keyboard()
    for layout in keyboard.LETTERS:
        for signs in (False, True):
            kb.layout, kb.signs = layout, signs
            keys = kb.keys(388)
            assert len({k for k, _l, _b in keys if k not in "-@?"}) == len([k for k, _l, _b in keys if k not in "-@?"])
            for k, _l, (x, y, w, h) in keys:
                assert kb.touch(x + w // 2, y + h // 2, 388) == k and h >= 54 and w >= 80
                assert x >= 0 and x + w <= 1280 and y >= 388 and y + h <= 636
    kb.reset()
    assert kb.apply("ö", "") == "Ö" and kb.apply("ß", "Gro") == "Groß" and kb.apply("WORD", "ein  zwei ") == "ein  "


def test_answer_and_send_again(loaded):
    cfg, m = loaded
    A.open_chat(cid(m, "#test"))
    render("chats", cfg)
    y, h, msg = A.HITS[0]
    assert screens.touch("chats", 100, y + 5, cfg) is True
    assert A.DRAFTS[A.S["chat"]].startswith("@[") and A.S["typing"]
    A.DRAFTS.clear()
    d = "d-" + fake_node.pubkey(0).hex()
    x = m.store.add(d, {"ts": time.time(), "own": True, "from": "", "text": "weg", "status": "failed", "note": "no", "snr": None, "hops": None, "mention": False})
    A.open_chat(d)
    assert any("tap to send again" in t for t in render("chats", cfg))
    y = next(yy for yy, _h, mm in A.HITS if mm is x)
    assert screens.touch("chats", 900, y + 5, cfg) is True
    assert "Send this message again?" in render("chats", cfg, False)
    assert screens.touch("chats", 900, A._input_y() + 20, cfg) is True and len(app.JOBS) == 1 and A.S["ask"] is None


def test_scrolling_stays_in_range(loaded):
    cfg, m = loaded
    c = cid(m, "Familie")
    for i in range(60):
        m._received(P.message(fake_node.FakeNode.channel(7, "Mama: Zeile %d " % i + "wort " * (i % 40))))
    A.open_chat(c)
    first = render("chats", cfg)
    assert any("Zeile 59" in t for t in first) and m.store.chats[c]["unread"] == 0
    seen = " ".join(first)
    for _ in range(80):
        tap("chats", cfg, A.OLDER)
        seen += " ".join(render("chats", cfg, False))
    assert all("Zeile %d " % i in seen + " " for i in range(60))                # paging up skips nothing
    top = A.S["scroll"]
    assert 0 < top <= A.S["total"]
    for _ in range(80):
        tap("chats", cfg, A.NEWER)
        render("chats", cfg, False)
    assert A.S["scroll"] == 0


def test_contacts_filter_search_message_delete(loaded):
    cfg, m = loaded
    A.on_nav("contacts")
    tx = render("contacts", cfg)
    assert "RP-Turm" in tx and "Repeater" in tx
    assert tap("contacts", cfg, A._filters()[2]) is True and len(A._found()) == 2
    tap("contacts", cfg, A._filters()[0])
    assert screens.touch("contacts", 1000, A.TOP + 30, cfg) is True and A.S["searching"]
    render("contacts", cfg)
    for k in "süd":
        assert key(cfg, k, "contacts") is True
    assert [c["name"][:4] for c in A._found()] == ["Jörg"]
    assert key(cfg, "DONE", "contacts") is True and A.S["query"] == "süd"
    assert screens.touch("contacts", 300, A.C_Y + 20, cfg) == "full" and A.S["contact"]
    assert "Message" in render("contacts", cfg)
    assert tap("contacts", cfg, A.ACTIONS[5]) and not app.JOBS and "Really delete?" in render("contacts", cfg, False)
    assert tap("contacts", cfg, A.ACTIONS[5]) and len(app.JOBS) == 1
    assert tap("contacts", cfg, A.ACTIONS[0]) == ("goto", "chats")
    A.on_nav("chats")
    assert A.S["chat"] == "d-" + fake_node.pubkey(1).hex()                      # the conversation is shown, not the list
    A.on_nav("chats")
    assert A.S["chat"] is None


def test_node_page(loaded):
    cfg, m = loaded
    m.note("Trace: a2 (SNR 5.5)")
    tx = render("node", cfg)
    assert "Heltec V4" in tx and "Advert near" in tx and "3 of 40" in tx
    boxes = A.NODE_BOXES
    assert tap("node", cfg, boxes[5]) and not app.JOBS and "Really restart?" in render("node", cfg, False)
    assert tap("node", cfg, boxes[5]) and len(app.JOBS) == 1
    m.state = "lost"
    assert tap("node", cfg, boxes[0]) is False and len(app.JOBS) == 1


def test_two_tiles_of_chats(loaded):
    """Channels and direct messages: a tile each, with their own pages; the arrow keys go through both."""
    cfg, m = loaded
    render("chats", cfg)
    left, right = A._chat_lists()
    assert len(left) == 3 and len(right) == 2 and left + right == m.chat_list()
    x, y, w, h = A.CH_BOX[1]
    assert screens.touch("chats", x + 200, y + 62 + A.ROW_H + 20, cfg) == "full" and A.S["chat"] == right[1]
    A.on_nav("chats")
    assert screens.touch("chats", x + 200, y + 62 + 2 * A.ROW_H + 20, cfg) is False             # nothing there
    assert screens.touch("chats", *[v + 5 for v in A.CH_PAGE[1][1][:2]], cfg) is False           # one page only: no buttons
    for k, sel in (("DOWN", 0), ("RIGHT", 3), ("DOWN", 4), ("LEFT", 1), ("END", 4), ("HOME", 0)):
        assert keys("chats", cfg, k) is True and A.S["sel"] == sel, k
        render("chats", cfg, False)
    assert keys("chats", cfg, "RIGHT", "ENTER") == "full" and A.S["chat"] == right[0]
    A.on_nav("chats")
    msg = m.store.chats[right[0]]["msgs"][-1]
    for i in range(10):
        m.store.add("d-%064x" % i, dict(msg, own=False))
    assert "DIRECT  1 / 2" in render("chats", cfg) and "CHANNELS" in render("chats", cfg)
    assert tap("chats", cfg, A.CH_PAGE[1][1]) is True and (A.S["page0"], A.S["page1"]) == (0, 1)
    assert "DIRECT  2 / 2" in render("chats", cfg, False)


def api(method, path, body=None):
    st, _h, raw = request(method, path, session_cookie(), body)
    return st, json.loads(raw)


def test_api_reading(loaded):
    cfg, m = loaded
    st, d = api("GET", "/api/mesh")
    assert st == 200 and [c["name"] for c in d["chats"]][:3] == ["Public", "#test", "Familie"] and d["node"]["info"]["name"] == "Büro Node"
    assert P.PUBLIC_KEY.hex() not in json.dumps(d) and (b"K" * 16).hex() not in json.dumps(d)          # no channel keys
    st, c = api("GET", "/api/chat?id=" + cid(m, "Public"))
    assert len(c["messages"]) == 2 and not c["more"] and c["max"] == 160 - 12 and c["blocked"] == ""
    for i in range(70):
        m._received(P.message(fake_node.FakeNode.channel(0, "A: %d" % i)))
    st, c = api("GET", "/api/chat?id=" + cid(m, "Public"))
    assert len(c["messages"]) == 50 and c["more"]
    st, e = api("GET", "/api/chat?id=%s&before=%d" % (cid(m, "Public"), c["messages"][0]["id"]))
    assert len(e["messages"]) == 22 and not e["more"]
    st, c = api("GET", "/api/contacts?q=s%C3%BCd&type=1")
    assert c["total"] == 1 and c["all"] == 5
    st, c = api("GET", "/api/chat?id=nix")
    assert st == 200 and c["messages"] == [] and c["blocked"]


def test_open_api_tells_nothing_private(loaded):
    st, _h, raw = request("GET", "/api/data", secure=False)
    assert st == 200 and b"Alice" not in raw and b"node" not in raw.lower() and json.loads(raw)["state"] == {"kind": "ok", "text": "online"}
    for p in ("/api/mesh", "/api/chat?id=x", "/api/contacts", "/api/app"):
        assert request("GET", p)[0] == 401


def test_api_writing_without_connection(loaded):
    cfg, m = loaded
    st, d = api("POST", "/api/send", {"id": cid(m, "Public"), "text": "hallo"})
    assert st == 200 and not d["ok"] and "not connected" in d["msg"]
    slot_id = {"slot": 7, "id": cid(m, "Familie")}
    assert api("POST", "/api/node", dict(slot_id, op="channel_key"))[1] == {"ok": True, "text": (b"K" * 16).hex()}
    assert not api("POST", "/api/node", {"op": "channel_key", "slot": 0, "id": cid(m, "Familie")})[1]["ok"]
    for bad in ({"op": "x"}, {}, {"op": "tx_power", "dbm": "a"}, {"op": "contact_delete", "key": 5}, {"op": "channel_delete", "slot": [1]},
                {"op": "chat_delete", "id": cid(m, "Public")}, {"op": "channel_delete", "slot": {}}):
        assert api("POST", "/api/node", bad)[1]["ok"] is False
    assert api("POST", "/api/read", {"all": True})[1]["ok"] and m.unread() == (0, 0)


def test_settings(loaded):
    cfg, m = loaded
    st, d = api("POST", "/api/app", {"node": {"host": " http://node.local:5001/x "}, "chat": {"days": 30, "names": " Bob ,, Ben", "beep_dm": False}})
    assert st == 200 and d["node"] == {"host": "node.local", "port": 5001, "via": "lan", "bt_addr": "", "bt_type": 0, "bt_name": "", "bt_pin_set": False}
    assert d["chat"]["names"] == "Bob, Ben" and d["chat"]["beep_mention"] is True and m.names == ("Bob", " Ben") and m.days == 30
    assert m._target == ("node.local", 5001) and m._restart
    for bad in ({"node": {"host": "a b"}}, {"node": {"host": "x", "port": 0}}, {"node": 1}, {"chat": {"days": 0}}, {"chat": {"days": True}},
                {"chat": {"layout": "fr"}}, {"node": {"host": "1.2.3.4:x"}}):
        assert api("POST", "/api/app", bad)[0] == 400
    assert cfg["app"]["node"]["host"] == "node.local"


def test_sounds(loaded, monkeypatch):
    cfg, m = loaded
    beeps = []
    monkeypatch.setattr(app.hal, "beep", lambda *a: beeps.append(a))
    for kind in ("dm", "mention", "channel"):
        app._alert(kind)
    assert len(beeps) == 2


def test_clock_page_shows_node_and_latest_messages(loaded):
    cfg, m = loaded
    tx = render("clock", cfg)
    assert "Online" in tx and "76 %  3.98 V" in tx and "LATEST MESSAGES" in tx
    assert len(A.CC_CHATS) == A.CC_ROWS
    screens._TIME["sec"] = ":99"
    assert len(render("clock", cfg, False)) <= 3                    # a second later: only the seconds
    newest = max((x["id"], c["id"]) for c in m.store.chats.values() for x in c["msgs"] if not x["own"])[1]
    assert A.CC_CHATS[0] == newest
    # tap on a message opens its conversation, tap on the node its page, the left side does nothing
    r = screens.touch("clock", 900, A.CC_ROW_Y + 20, cfg)
    assert r == ("goto", "chats")
    screens.on_nav("chats")
    assert A.S["chat"] == newest and not m.store.chats[newest]["unread"]
    assert screens.touch("clock", 900, 150, cfg) == ("goto", "node")
    assert screens.touch("clock", 300, 300, cfg) is False
    A.on_nav("clock")


def test_pages_with_a_node_without_battery(loaded):
    """Powered by USB only, the node reports 0 V: there is no percentage."""
    cfg, m = loaded
    m.battery = P.battery(b"\x0c\0\0")
    assert m.battery == (0, None)
    tx = render("clock", cfg)
    assert "Online" in tx and "LATEST MESSAGES" in tx and not any(" V" in t for t in tx)
    render("node", cfg)


def test_clock_page_without_connection(loaded):
    cfg, m = loaded
    m.state = "lost"
    tx = render("clock", cfg)
    assert "Not reachable" in tx and not any(" V" in t for t in tx)
    m.channels.clear()                                              # after a restart: channels not loaded yet
    n = len(A.CC_CHATS)
    render("clock", cfg)
    assert len(A.CC_CHATS) == n
    m.store.chats.clear()
    m.state = "off"
    tx = render("clock", cfg)
    assert "No node" in tx and "No messages yet" in tx
    cfg["widgets"]["clock"]["split"] = False
    assert "LATEST MESSAGES" not in render("clock", cfg) and screens.touch("clock", 900, 150, cfg) is False


def keys(name, cfg, *ks):
    r = None
    for k in ks:
        r = screens.key(name, k, cfg)
    return r


def test_usb_keyboard_operates_the_pages(loaded, monkeypatch):
    cfg, m = loaded
    monkeypatch.setitem(app.usb_keyboard.STATE, "device", "1:2")
    assert keys("clock", cfg, "F2") == ("goto", "chats") and keys("chats", cfg, "F9") is False
    ids = m.chat_list()
    assert keys("chats", cfg, "ENTER") is False and keys("chats", cfg, "DOWN", "DOWN") is True and A.S["sel"] == 1
    render("chats", cfg)
    assert keys("chats", cfg, "ENTER") == "full" and A.S["chat"] == ids[1]
    render("chats", cfg)
    assert keys("chats", cfg, *"Hallö  du", "WORD", "x", "BACKSPACE") is True and not A.S["typing"]
    assert A.DRAFTS[ids[1]] == "Hallö  "
    assert "Hallo  " in render("chats", cfg, False)                                # the dots of the ö are drawn separately
    assert keys("chats", cfg, "ENTER") is True and len(app.JOBS) == 1 and ids[1] not in A.DRAFTS
    assert keys("chats", cfg, "ENTER") is True and len(app.JOBS) == 1          # nothing written: nothing sent
    keys("chats", cfg, "HOME")
    render("chats", cfg, False)
    assert keys("chats", cfg, "ESC") == "full" and A.S["chat"] is None
    A.on_nav("contacts")
    assert keys("contacts", cfg, *"süd") is True and len(A._found()) == 1
    render("contacts", cfg)
    assert keys("contacts", cfg, "ENTER") == "full" and A.S["contact"]
    assert keys("contacts", cfg, "ENTER") == ("goto", "chats") and A.S["chat"].startswith("d-")
    A.on_nav("contacts")
    keys("contacts", cfg, *"zz")
    assert keys("contacts", cfg, "ESC") is True and A.S["query"] == "" and keys("contacts", cfg, "ESC") is False


def test_new_channel_on_the_display(loaded):
    cfg, m = loaded
    m.link = None
    assert "+ Channel" in render("chats", cfg)
    assert tap("chats", cfg, A.ADD) == "full"
    tx = render("chats", cfg)
    assert "New channel" in tx and "Create" in tx and any("random key" in t for t in tx)
    assert keys("chats", cfg, "ENTER") is True and not app.JOBS                 # no name yet
    for k in ("w", "e", "g"):
        key(cfg, k)
    assert A._new_name() == "Weg"
    assert tap("chats", cfg, A.N_KINDS[1]) is True and A._new_name() == "#weg"
    assert any("#weg" in t for t in render("chats", cfg, False))
    A.S["new"]["name"] = "PUBLIC"
    assert A._new_name() == "Public"
    A.S["new"]["name"] = "#Ämter Nord"
    assert A._new_name() == "#ämter-nord"
    A.S["new"]["name"] = "ä" * 20
    assert "The name is too long" in render("chats", cfg, False) and keys("chats", cfg, "ENTER") and not app.JOBS
    assert keys("chats", cfg, "TAB") is True and A.S["new"]["private"]
    A.S["new"]["name"] = "Weg"
    assert key(cfg, "DONE") is True and len(app.JOBS) == 1 and A.S["new"]["busy"]
    assert key(cfg, "DONE") is True and len(app.JOBS) == 1                      # only once
    assert keys("chats", cfg, "ESC") == "full" and A.S["new"] is None


def test_qr_code_of_a_channel(loaded):
    cfg, m = loaded
    c = cid(m, "Familie")
    A.open_chat(c)
    assert "QR code" in render("chats", cfg)
    assert tap("chats", cfg, A.QR_BTN) == "full" and A.S["share"] == c
    tx = render("chats", cfg)
    assert "Familie" in tx and (b"K" * 16).hex()[:16] in tx
    assert render("chats", cfg, False) == []
    assert tap("chats", cfg, A.SHARE_BACK) == "full" and A.S["share"] is None and A.S["chat"] == c
    A.open_chat("d-" + fake_node.pubkey(0).hex())
    assert "QR code" not in render("chats", cfg)
    st, d = api("POST", "/api/node", {"op": "channel_share", "id": c})
    assert d["ok"] and d["text"] == "meshcore://channel/add?name=Familie&secret=" + (b"K" * 16).hex()
    assert len(d["qr"]) == 37 and set("".join(d["qr"])) == {"0", "1"}
    for bad in ("", "x", "d-" + "0" * 64):
        assert not api("POST", "/api/node", {"op": "channel_share", "id": bad})[1]["ok"]
    assert request("POST", "/api/node", "", {"op": "channel_share", "id": c})[0] == 401
    assert P.channel_link("Küche & Bad+", bytes(16)).startswith("meshcore://channel/add?name=K%C3%BCche%20%26%20Bad%2B&secret=00")
