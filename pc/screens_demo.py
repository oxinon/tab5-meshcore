"""Pictures of the display pages with the simulated node:  M5_PIL=1 python3 pc/screens_demo.py FOLDER [--upright]"""
import asyncio
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]

import config_store  # noqa: E402
config_store.set_data_dir(tempfile.mkdtemp())
import M5  # noqa: E402
import app  # noqa: E402
import app_screens as A  # noqa: E402
import display as disp  # noqa: E402
import display_lock  # noqa: E402
import fake_node  # noqa: E402
import live_state  # noqa: E402
import ntp_clock  # noqa: E402
import screens  # noqa: E402

OUT = sys.argv[1]


async def main():
    os.makedirs(OUT, exist_ok=True)
    ntp_clock._source, ntp_clock._ntp_ok = "pc", True
    live_state.STATE["net"] = {"mode": "sta", "ip": "192.0.2.40", "ssid": "Heimnetz", "sta_ok": True}
    node = await fake_node.FakeNode().start()
    fake_node.demo_messages(node)
    cfg = config_store.load_config()
    cfg["app"]["node"].update(host="127.0.0.1", port=node.port)
    upright = "--upright" in sys.argv
    d = disp.Display()
    if upright:
        d.turn(True)
        screens.arrange(True)
    d.raise_errors = True

    def shot(label, page, full=True):
        if full:
            screens.draw_all(d, page, cfg)
        else:
            screens.draw_screen(d, page, cfg, False)
        M5.Lcd.save_ppm("{}/{}.ppm".format(OUT, label))

    app.setup(cfg, lambda: None)
    shot("0_offline", "node")
    shot("0_clock_off", "clock")
    tasks = [asyncio.create_task(t) for t in app.tasks(cfg)]
    while not app.M.online:
        await asyncio.sleep(0.05)
    m = app.M
    ids = {m.chat_name(c): c for c in m.chat_list()}
    shot("1_clock", "clock")
    shot("2_chats", "chats")
    await m.send(ids["#test"], "Test angekommen, danke!")
    await asyncio.sleep(0.5)
    A.open_chat(ids["#test"])
    shot("3_channel", "chats")
    A.on_nav("chats")
    A.start_new()
    A.S["new"]["name"] = "Familie"
    shot("11_new_channel", "chats")
    A.S["scan"] = {"what": "channel", "kind": 0, "state": "run", "name": "", "key": b"", "text": ""}
    shot("13_scan", "chats")
    A.S["scan"].update(state="found", name="Grüne Küche", key=bytes(range(16)))
    shot("14_scan_found", "chats", False)
    A.S["scan"] = A.S["new"] = None
    A.open_chat(ids["Familie"])
    A.S["share"] = ids["Familie"]
    shot("12_qr", "chats")
    node.ack_after = None
    await m.send(ids["Alice"], "Ja, seit heute früh läuft es. Schöne Größe!")
    await asyncio.sleep(0.8)
    node.ack_after = 0.05
    await m.send(ids["Alice"], "Über den Repeater am Turm klappt's auch.")
    await asyncio.sleep(0.3)
    A.open_chat(ids["Alice"], typing=True)
    A.DRAFTS[ids["Alice"]] = "Übermorgen könnte ich vorbeikommen, dann schauen wir uns die Antenne auf dem Dach an. Passt das"
    shot("4_keyboard", "chats")
    A.KB.signs = True
    shot("5_signs", "chats", False)
    A.on_nav("contacts")
    shot("6_contacts", "contacts")
    A.S["share"] = "me"
    shot("15_me", "contacts")
    A.S["share"] = None
    A.S["contact"] = next(k for k, c in m.contacts.items() if c["name"].startswith("J"))
    shot("7_contact", "contacts")
    rep = A.S["contact"] = next(k for k, c in m.contacts.items() if c["name"] == "RP-Turm")
    shot("17_repeater", "contacts")
    A._manage()
    A.S["rep"]["text"] = "geheim"
    shot("18_rep_login", "contacts")
    for job in (m.repeaters.login(rep, "geheim"), m.repeaters.status(rep), m.repeaters.command(rep, "get radio"), m.repeaters.command(rep, "neighbors")):
        assert (await job)[0]
    A.S["rep"].update(text="", typing=False)
    shot("19_rep_status", "contacts")
    A.S["rep"].update(tab="console", text="set tx 2", typing=True)
    shot("20_rep_console", "contacts")
    A.on_nav("contacts")
    if os.environ.get("M5_MAP"):               # loads real tiles from the internet
        import tiles
        A.on_nav("map")
        shot("16_map", "map")
        while tiles._WANT:
            await asyncio.sleep(0.1)
            shot("16_map", "map", False)
        A.VIEW["sel"] = next(k for k, c in m.contacts.items() if c["name"] == "Alice")
        shot("16_map", "map", False)
    A.on_nav("node")
    await m.trace()
    shot("8_node", "node")
    A._open_connection()
    A.S["con"]["nodes"] = [{"addr": "01:02:03:04:05:06", "type": 0, "name": "MeshCore-Garden", "rssi": -58}, {"addr": "01:02:03:04:05:07", "type": 0, "name": "MeshCore-Büro", "rssi": -81}]
    shot("26_connection", "node")
    A.S["con"].update(pick=A.S["con"]["nodes"][0], text="1234")
    A.KB.reset("Connect", shift=False)
    A.KB.signs = True
    shot("27_connection_pin", "node")
    A.S["con"] = None
    A._open_settings()
    while A.S["set"]["busy"]:
        await asyncio.sleep(0.05)
    for i in range(4):
        A.S["set"]["tab"] = i
        shot("21_settings_%d" % i, "node")
    for i, k in enumerate(("name", "freq", "preset", "max_hops", "clock", "bw")):
        t = next(t for t in A.N.table(m) if t[0] == k)
        A.S["set"].update(key=k, text=str(t[5]))
        A.KB.reset("Save", shift=False)
        A.KB.signs = t[3] == "num"
        shot("22_setting_%s" % k, "node")
    A.S["set"] = None
    shot("9_system", "system")
    cfg["lock"]["enabled"] = True
    display_lock.set_pin("2468")
    shot("23_clock_locked", "clock")
    display_lock.gate("chats", cfg)
    for k in "246":
        display_lock.key(k)
    shot("24_pin", display_lock.PAGE)
    display_lock.key("ENTER")
    shot("25_pin_wrong", display_lock.PAGE, False)
    cfg["lock"]["enabled"] = False
    m.state = "lost"
    shot("10_clock_lost", "clock")
    for t in tasks:
        t.cancel()
    await node.stop()

asyncio.run(main())
