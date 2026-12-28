"""Messenger against the simulated node: connection, channels, contacts, messages, confirmations, saving."""
import asyncio
import json
import time

import pytest

import fake_node
import hal
import mesh
import mesh_link
import mesh_proto as P
import mesh_store
import mesh_text
import ntp_clock


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(ntp_clock, "_source", "pc")


async def until(check, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.01)
    return False


def play(tmp_path, story, before=None, **kw):
    """Runs story(node, mesh) with a connected messenger."""
    async def main():
        node = await fake_node.FakeNode().start()
        if before:
            before(node)
        m = mesh.Mesh(str(tmp_path / "messages.jsonl"))
        m.configure("127.0.0.1", node.port, **kw)
        tasks = [asyncio.create_task(m.run()), asyncio.create_task(m.keep())]
        try:
            assert await until(lambda: m.online), (m.state, m.text)
            await story(node, m)
        finally:
            m.store.flush()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if m.link:
                m.link.close()
            await node.stop()
    asyncio.run(main())


def chat(m, name):
    return next(c["chat"] for c in m.channels.values() if c["name"] == name)


def dm(i):
    return "d-" + fake_node.pubkey(i).hex()


def texts(m, cid):
    return [x["text"] for x in (m.store.chats.get(cid) or {"msgs": []})["msgs"]]


def test_start_loads_everything(tmp_path):
    async def story(node, m):
        assert {i: c["name"] for i, c in m.channels.items()} == {0: "Public", 1: "#test", 7: "Familie"}
        assert m.info["name"] == "Büro Node" and m.info["firmware"] == "v1.19.0" and m.info["max_contacts"] == 350
        assert (m.info["freq"], m.info["bw"], m.info["sf"], m.info["cr"]) == (869.618, 62.5, 8, 8)
        assert m.battery == (3.982, 76) and m.wifi["ssid"] == "Heimnetz"
        assert [c["name"] for c in m.contact_list()] == ["Alice", "RP-Turm", "Wetter Dach", "Jörg Süd 🚲", "Raum Nord"]
        assert [c["hops"] for c in m.contact_list()] == [0, 1, 3, 2, None]
        assert [c["name"] for c in m.contact_list(query="SÜD")] == ["Jörg Süd 🚲"]
    play(tmp_path, story)


def test_kept_messages_get_the_senders_time_and_live_ones_the_arrival(tmp_path):
    now = int(time.time())
    alerts = []

    async def story(node, m):
        m.on_alert = alerts.append
        a = m.store.chats[dm(0)]
        assert a["msgs"][0]["ts"] == now - 500 and a["unread"] == 1 and a["name"] == "Alice"
        assert abs(m.store.chats[chat(m, "Public")]["msgs"][0]["ts"] - now) < 5          # implausible clock of the sender
        node.incoming(node.dm(0, "live", now - 500, snr=-3.25))
        assert await until(lambda: len(a["msgs"]) == 2)
        x = a["msgs"][1]
        assert abs(x["ts"] - now) < 5 and (x["snr"], x["hops"], x["from"]) == (-3.25, 0, "Alice")
        node.incoming(node.channel(1, "Joe: hallo büro node!", now))
        node.incoming(node.channel(1, "Büro Node: bin ich nicht", now))
        assert await until(lambda: len(texts(m, chat(m, "#test"))) == 2)
        assert [y["mention"] for y in m.store.chats[chat(m, "#test")]["msgs"]] == [True, False]
        assert alerts == ["dm", "mention", "channel"] and m.unread() == (5, 2)
        m.read(dm(0))
        assert m.unread() == (3, 1)

    def before(node):
        node.queue += [node.dm(0, "kept", now - 500), node.channel(0, "Bob: x", 5)]
    play(tmp_path, story, before)


def test_channel_message_and_limits(tmp_path):
    async def story(node, m):
        cid = chat(m, "Familie")
        assert await m.send(cid, "  Grüße\n👍 ") == (True, "Sent")
        assert node.sent == [("channel", 7, "Grüße 👍")]
        assert m.max_bytes(cid) == 160 - len("Büro Node: ".encode()) and m.max_bytes(dm(0)) == 160
        assert not (await m.send(cid, "ä" * 80))[0] and not (await m.send(cid, "  "))[0] and len(node.sent) == 1
        node.refuse[3] = 4
        ok, why = await m.send(cid, "nein")
        assert not ok and "not possible" in why
        x = m.store.chats[cid]["msgs"][-1]
        assert x["status"] == "failed" and x["own"]
        del node.refuse[3]
        assert (await m.resend(cid, x["id"]))[0] and texts(m, cid) == ["Grüße 👍", "nein"]
        assert m.store.chats[cid]["msgs"][-1]["status"] == "" and not (await m.resend(cid, x["id"]))[0]
    play(tmp_path, story)


def test_direct_message_is_confirmed(tmp_path):
    async def story(node, m):
        assert (await m.send(dm(1), "Hallo"))[0]
        x = m.store.chats[dm(1)]["msgs"][0]
        assert x["status"] == "pending"
        assert await until(lambda: x["status"] == "delivered")
        assert x["note"] == "2 hops, 420 ms" and node.sent[0][1:] == (fake_node.pubkey(1)[:6], "Hallo")
        node.ack_after = 0                                  # confirmation right behind the answer
        await m.send(dm(0), "schnell")
        y = m.store.chats[dm(0)]["msgs"][0]
        assert await until(lambda: y["status"] == "delivered") and y["note"].startswith("direct")
        node.ack_after = None
        await m.send(dm(3), "Raum")
        z = m.store.chats[dm(3)]["msgs"][0]
        assert await until(lambda: z["status"] == "unconfirmed", 3)
        for i in (2, 4):                                    # repeater, sensor
            assert not (await m.send(dm(i), "nein"))[0]
        assert not (await m.send("d-" + "0" * 64, "nein"))[0]
        stamps = [c[3:7] for c in node.commands if c[0] == 2]
        assert len(set(stamps)) == 3
    play(tmp_path, story)


def test_unknown_sender_becomes_known(tmp_path):
    async def story(node, m):
        node.incoming(node.dm(9, "wer bin ich"))
        short = "d-" + fake_node.pubkey(9).hex()[:12]
        assert await until(lambda: short in m.store.chats)
        assert m.can_write(short) and m.chat_name(short) == short[2:]
        node.contacts[9] = ["Neu", 1, int(time.time()), 1, int(time.time()) + 5]
        m._contacts_changed = True
        assert await until(lambda: dm(9) in m.store.chats, 8)
        assert short not in m.store.chats and m.chat_name(dm(9)) == "Neu" and m.store.chats[dm(9)]["unread"] == 1
        node.push(b"\x8f" + fake_node.pubkey(9))            # the node dropped it again: the conversation stays
        assert await until(lambda: len(m.contacts) == 5)
        node.incoming(node.dm(9, "noch da"))
        assert await until(lambda: len(texts(m, dm(9))) == 2)
        assert m.chat_name(dm(9)) == "Neu"
    play(tmp_path, story)


def test_node_that_stops_answering(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh, "HEARTBEAT_S", 0.2)
    monkeypatch.setattr(mesh_link, "ANSWER_MS", 200)
    real = mesh.Mesh._request

    async def quick(self, data, want, timeout_ms=5000, item=None):
        return await real(self, data, want, 200, item)
    monkeypatch.setattr(mesh.Mesh, "_request", quick)

    async def story(node, m):
        node.mute.add("all")
        assert await until(lambda: m.state == "lost") and "no answer" in m.text
        ok, why = await m.send(chat(m, "Public"), "weg")
        assert not ok and m.store.chats[chat(m, "Public")]["msgs"][-1]["status"] == "failed"
        node.mute.clear()
        m._wake = True
        assert await until(lambda: m.online) and node.connections == 2
    play(tmp_path, story)


def test_other_client_and_new_address(tmp_path, monkeypatch):
    async def pause(self, s):
        waits.append(s)
        for _ in range(3000 if s == mesh.DISPLACED_S else 1):
            if self._wake:
                break
            await asyncio.sleep(0.01)
        self._wake = False
    waits = []
    monkeypatch.setattr(mesh.Mesh, "_pause", pause)

    async def story(node, m):
        for n in range(3):
            assert await until(lambda: m.online and node.connections == n + 1)
            node.kick()
            assert await until(lambda: not m.online)
        assert await until(lambda: m.state == "displaced") and waits[-1] == 60
        m.reconnect()
        assert await until(lambda: m.online)
        m.configure("", 5000)
        assert await until(lambda: m.state == "off")
    play(tmp_path, story)


def test_add_contact(tmp_path):
    async def story(node, m):
        key = bytes(range(32)).hex()
        m.store.chats.pop("x", None)
        assert await m.add_contact(1, "ä" * 15, key) == (True, "Contact added")
        i = next(iter(node.keys))
        assert node.contacts[i][:4] == ["ä" * 15, 1, 0, 255] and m.contacts[key]["name"] == "ä" * 15 and m.contacts[key]["hops"] is None
        n = len(node.commands)
        assert await m.add_contact(1, "Other", key) == (False, "This contact already exists") and len(node.commands) == n
        del m.contacts[key]                                 # known only to the node: must not be written again
        assert not (await m.add_contact(1, "Other", key))[0] and m.contacts[key]["name"] == "ä" * 15 and len(node.keys) == 1
        assert not (await m.add_contact(1, "Me", m.info["key"]))[0]
        node.refuse[9] = 3
        r = await m.add_contact(1, "Full", "ab" * 32)
        assert not r[0] and "full" in r[1] and "ab" * 32 not in m.contacts
        assert (await m.send("d-" + key, "Hallo"))[0]
        assert (await m.remove_contact(key))[0] and key not in m.contacts
    play(tmp_path, story)


def test_channels_and_settings(tmp_path):
    async def story(node, m):
        assert not (await m.create_channel("public"))[0] and not (await m.create_channel(""))[0]
        assert not (await m.create_channel("x", "abc"))[0] and not (await m.create_channel("#x", "00" * 16))[0]
        assert (await m.create_channel("#hafen"))[0] and node.channels[2] == ("#hafen", fake_node.name_key("#hafen"))
        assert (await m.create_channel("Geheim", "00 11 22 33 " * 4))[0] and node.channels[3][1] == bytes.fromhex("00112233") * 4
        assert (await m.create_channel("#bucht", fake_node.name_key("#bucht").hex()))[0] and (await m.delete_channel(4))[0]    # from a QR code
        cid = chat(m, "#hafen")
        await m.send(cid, "da")
        assert (await m.delete_channel(2))[0] and 2 not in node.channels and cid not in m.store.chats and 2 not in m.channels
        node.channels[3] = ("Anders", b"x" * 16)            # changed in the phone app meanwhile: do not delete the wrong one
        assert not (await m.delete_channel(3))[0] and 3 in node.channels
        assert (await m.delete_channel(0))[0] and (await m.create_channel("Public"))[0] and node.channels[0][1] == P.PUBLIC_KEY
        assert (await m.set_name("Küche"))[0] and m.info["name"] == "Küche"
        assert (await m.set_tx_power(10))[0] and m.info["tx_power"] == 10 and not (await m.set_tx_power(23))[0]
        assert (await m.set_scope("#de"))[0] and (node.scope, m.scope) == ("de", "de")
        assert node.commands[-1] == b"\x3f" + b"de".ljust(31, b"\0") + fake_node.name_key("#de")
        assert (await m.set_scope(""))[0] and node.commands[-1] == b"\x3f"
        assert (await m.advert(True))[0] and node.commands[-1] == b"\x07\x01" and (await m.advert(False))[0] and node.commands[-1] == b"\x07"
        assert await m.cli("ver") == (True, "v1.19.0")
        ok, text = await m.trace()
        assert ok and text == "Trace: a2 (SNR 5.5), 3f (SNR -2.5)", text
        assert (await m.reset_path(fake_node.pubkey(1).hex()))[0] and m.contacts[fake_node.pubkey(1).hex()]["hops"] is None
        assert (await m.remove_contact(fake_node.pubkey(0).hex()))[0] and 0 not in node.contacts and len(m.contacts) == 4
        assert (await m.reboot())[0] and await until(lambda: not m.online)
    play(tmp_path, story)


def test_old_firmware_without_command_line(tmp_path):
    async def story(node, m):
        assert m.wifi == {} and not (await m.cli("ver"))[0]
    play(tmp_path, story, lambda n: setattr(n, "version", 9))


def test_messages_survive_a_restart(tmp_path):
    async def first(node, m):
        node.incoming(node.dm(0, "Grüße 👍"))
        node.incoming(node.channel(1, "Bob: eins"))
        assert await until(lambda: len(m.store.chats) == 2)
        m.read(dm(0))
        node.ack_after = None
        await m.send(dm(1), "offen")
        assert await until(lambda: m.store.since is not None)

    async def second(node, m):
        assert texts(m, dm(0)) == ["Grüße 👍"] and m.chat_name(dm(0)) == "Alice"
        assert m.unread() == (1, 0) and m.store.chats[dm(1)]["msgs"][0]["status"] == "unconfirmed"
        node.incoming(node.dm(0, "neu"))
        assert await until(lambda: len(texts(m, dm(0))) == 2)
        ids = [x["id"] for c in m.store.chats.values() for x in c["msgs"]]
        assert len(set(ids)) == 4
    play(tmp_path, first)
    play(tmp_path, second)


def _msg(text, ts=2e9, own=False):
    return {"ts": ts, "own": own, "from": "x", "text": text, "status": "", "note": "", "snr": None, "hops": None, "mention": False}


def test_store_keeps_file_small_and_skips_damaged_lines(tmp_path):
    async def main():
        path = tmp_path / "m.jsonl"
        s = mesh_store.Store(str(path))
        for i in range(700):
            s.add("c-1", _msg("n%d" % i))
        s.add("d-1", _msg("alt", 5))
        s.flush()
        assert s.lines == 701 and s.needs_compact()
        s.prune(1000)
        await s.compact()
        assert s.lines == 100 and not s.needs_compact() and "d-1" not in s.chats
        with open(path, "ab") as f:
            f.write(b'{"i": 1, "c": "c-1"\n\xff\xfe\n{"D":1}\n')
        s.add("c-1", _msg("danach"))
        s.flush()
        with open(path, "ab") as f:
            f.write(b'{"i": 9')                             # power failure while writing
        t = mesh_store.Store(str(path))
        await t.load()
        t.add("c-2", _msg("nach dem Ausfall"))
        t.flush()
        u = mesh_store.Store(str(path))
        await u.load()
        assert u.chats["c-2"]["msgs"][0]["text"] == "nach dem Ausfall"
        t.next_id -= 1
        got = [m["text"] for m in t.chats["c-1"]["msgs"]]
        assert len(got) == 100 and got[0] == "n601" and got[-1] == "danach" and t.next_id == s.next_id
    asyncio.run(main())


def test_store_without_space(tmp_path):
    s = mesh_store.Store(str(tmp_path / "missing" / "m.jsonl"))
    s.add("c-1", _msg("x"))
    s.flush()
    assert "could not be saved" in s.error and len(s.chats["c-1"]["msgs"]) == 1
    asyncio.run(s.compact())
    assert s.error


def test_frames_in_pieces_and_with_garbage():
    p = P.Parser()
    data = b"xx>\0\0>\xff\xff" + b">\x02\x00ab" + b">\x01\x00>" + b">\x03\x00abc"
    out = []
    for i in range(len(data)):
        out += p.feed(data[i:i + 1])
    assert out == [b"ab", b">", b"abc"] and P.Parser().feed(data) == out


def test_text_for_the_display():
    assert mesh_text.shown("„ok“ – é 漢字 🦊🦊") == '"ok" - e ? (*)'
    assert mesh_text.shown("Grüße") == "Grüsse" and mesh_text.shown("u\u0308") == "ü" and mesh_text.shown("👍🏽") == "(+1)"
    assert mesh_text.ascii_of("Öä") == "Oa"
    assert mesh_text.clean("a\r\nb\0\x1b[31m\u202e") == "a b  [31m"
    assert mesh_text.decode("Grü".encode()[:-1]) == "Gr" and mesh_text.decode(b"a\xff\xc3\xa4b\xe2\x82") == "aäb"
    assert P.cut("äää", 5) == "ää" and P.pad("ä" * 20, 31) == ("ä" * 15).encode() + b"\0"


def test_mentions():
    f = mesh_text.mentions
    assert f("Bob: hi @[Büro Node]", ["büro node"]) and f("Bob: BÜRO NODE?", ["Büro Node"]) and f("Bob: joe!", ["Joe"])
    assert not f("Joe: hi", ["Joe"]) and not f("Bob: joey", ["Joe"]) and not f("Bob: xjoe", ["Joe"]) and not f("Bob: x", ["", " "])


def test_room_message_names_the_author(tmp_path):
    async def story(node, m):
        frame = b"\x07" + fake_node.pubkey(3)[:6] + bytes([255, 2]) + bytes(4) + fake_node.pubkey(1)[:4] + b"im Raum"
        node.incoming(frame)
        assert await until(lambda: texts(m, dm(3)) == ["im Raum"])
        assert m.store.chats[dm(3)]["msgs"][0]["from"] == "Jörg Süd 🚲"
    play(tmp_path, story)


def test_repeaters_that_pass_on_a_message_are_counted(tmp_path, monkeypatch):
    """Channel: read with the key. Direct message: recognised by both ends and the length. Nobody else's packets count."""
    monkeypatch.setattr(mesh, "ECHO_S", 0.6)

    async def story(node, m):
        cid = chat(m, "#test")
        assert (await m.send(cid, "Grüße 👍"))[0]
        x = m.store.chats[cid]["msgs"][-1]
        assert await until(lambda: x.get("reps") == 2)                      # a2, 3f and a2 > 3f: two repeaters
        node.scope = "de"                                                   # with region the packet has 4 bytes more
        await m.send(cid, "Region")
        y = m.store.chats[cid]["msgs"][-1]
        assert await until(lambda: y.get("reps") == 2)
        node.contacts[0][3] = 255
        await m.rescan()
        await m.send(dm(0), "Moin")                                         # flood
        a = m.store.chats[dm(0)]["msgs"][-1]
        await m.send(dm(1), "Moin")                                         # known route with 2 hops
        b = m.store.chats[dm(1)]["msgs"][-1]
        assert await until(lambda: a.get("reps") == 2 and b.get("reps") == 2 and a["status"] == b["status"] == "delivered")
        node.relays = []
        await m.send(cid, "Hört mich jemand?")
        none = m.store.chats[cid]["msgs"][-1]
        assert none.get("reps") is None
        assert await until(lambda: none.get("reps") == 0)                   # only after the time is over
        long = "x" * m.max_bytes(cid)                                       # does not fit into the report of the node: unknown, not 0
        await m.send(cid, long)
        assert await until(lambda: not m._echoes)
        assert "reps" not in m.store.chats[cid]["msgs"][-1]
        for bad in (b"\x88", b"\x88\0\0\x15", b"\x88\0\0\x15\xc1a", b"\x88\0\0\x15\x05ab", b"\x88\0\0\x14\0\0\0\0", b"\x88\0\0\x15\0abc"):
            m._heard(P.radio_packet(bad))
        m.store.flush()
        s = mesh_store.Store(m.store.path)
        await s.load()
        assert [z.get("reps") for z in s.chats[cid]["msgs"]] == [2, 2, 0, None] and s.chats[dm(0)]["msgs"][0]["status"] == "delivered"
        await s.compact()
        s = mesh_store.Store(m.store.path)
        await s.load()
        assert [z.get("reps") for z in s.chats[cid]["msgs"]] == [2, 2, 0, None]
    play(tmp_path, story)


def test_node_that_does_not_report_packets(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh, "ECHO_S", 0.2)

    async def story(node, m):
        cid = chat(m, "#test")
        await m.send(cid, "Moin")
        assert await until(lambda: not m._echoes)
        assert "reps" not in m.store.chats[cid]["msgs"][-1]
    play(tmp_path, story, before=lambda n: setattr(n, "radio", False))
