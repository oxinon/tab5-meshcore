"""Messenger, pages and settings under real MicroPython (unix port), against the simulated node: finds calls that only exist in
CPython.  Usage:  bash pc/mpy_flow.sh   (starts pc/fake_node.py and this file, must end with OK)"""
import os
import sys
HERE = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
sys.path.insert(0, HERE)
sys.path.insert(0, HERE + "/..")
try:
    import ssl  # noqa: F401
except ImportError:                      # this unix build has no TLS; nothing is fetched here
    sys.modules["ssl"] = object()
import asyncio
import time
import config_store
PORT, DATA = int(sys.argv[1]), sys.argv[2]
config_store.set_data_dir(DATA)
import M5
import app
import app_screens as A
import display as disp
import display_lock as L
import hal
import levels
import mesh
import mesh_proto as P
import mesh_store
import mesh_text
import ntp_clock
import scanner
import wifi_manager
import wifi_page
import tiles
import screens
import fake_camera
import fake_tiles

M5.hal_axes = hal.ACCEL_RIGHT, hal.ACCEL_UP
cfg = config_store.load_config()


def save():
    config_store.save_config(cfg)


app.setup(cfg, save)
ntp_clock._source = "pc"
d = disp.Display()
d.raise_errors = True


class Writer:
    secure = True

    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += bytes(b)

    async def drain(self):
        pass


async def api(method, path, body=b""):
    w = Writer()
    route, _, qs = path.partition("?")
    q = dict([p.split("=", 1) for p in qs.split("&") if p])
    assert await app.route(method, route, q, body, w, {}), path
    return w.data


async def until(check, s=8):
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < s * 1000:
        if check():
            return
        await asyncio.sleep_ms(20)
    raise AssertionError("timeout")


def draw(page):
    screens.draw_all(d, page, cfg)
    screens.draw_screen(d, page, cfg, False)


def press(*keys):
    for k in keys:
        box = [b for kk, _l, b in A.KB.keys(A.KB_Y) if kk == k][0]
        assert screens.touch("chats", box[0] + 20, box[1] + 20, cfg) is True, k
        screens.draw_screen(d, "chats", cfg, False)


def main_py():
    """The functions of main.py without its start."""
    src = open(HERE + "/../main.py").read()
    ns = {"__name__": "main_test"}
    exec(src[:src.index("\ntry:\n    asyncio.run(main())")], ns)
    return ns


async def locked():
    """The display loop of main.py with the display lock: keypad, unlocking, locking after the time."""
    ns, seen, draw_gen = main_py(), [], screens.draw_gen
    taps, nav = ns["TAPS"], dict(screens._tabs())

    def spy(dd, name, *a):
        seen.append(name)
        return draw_gen(dd, name, *a)

    async def at(box, page):
        taps.append((box[0] + box[2] // 2, box[1] + box[3] // 2))
        await until(lambda: not taps and seen[-1] == page)

    def later(ms):
        L._S["last"] = time.ticks_add(L._S["last"], -ms)
    L.change(cfg, {"enabled": True, "minutes": 5, "pin": "2468"}, save)
    L._PIN[0] = None                                        # read it from the file, as after a restart
    assert L.locked(cfg) and config_store.load_config()["lock"]["enabled"]
    cfg["general"]["start_screen"] = "chats"
    screens.draw_gen = spy
    loop = asyncio.create_task(ns["display_task"](d, cfg))
    await until(lambda: seen)
    assert seen[0] == "clock"
    await at(nav["system"], L.PAGE)
    await at(nav["clock"], "clock")
    await at(nav["system"], L.PAGE)
    later(L.PAD_IDLE_MS)                                    # keypad left alone
    await until(lambda: seen[-1] == "clock")
    L.used()
    levels.change(cfg, {"locked": 0, "brightness": 80}, save)      # locked and left alone: off, the first touch only wakes it
    assert M5.Lcd.brightness == 204
    later(L.AWAKE_MS)
    await until(lambda: M5.Lcd.brightness == 0)
    taps.append((nav["contacts"][0] + 20, nav["contacts"][1] + 20))
    await until(lambda: M5.Lcd.brightness == 204)
    assert seen[-1] == "clock" and not taps
    await at(nav["contacts"], L.PAGE)
    for k in "2468":
        await at(L.PAD[L.KEYS.index(k)], L.PAGE)
    await at(L.PAD[L.KEYS.index("OK")], "contacts")
    await at(nav["system"], "system")
    del seen[:]
    later(5 * 60000)
    taps.append((nav["chats"][0] + 20, nav["chats"][1] + 20))       # too late: this tap does not count
    await until(lambda: seen and seen[-1] == "clock")
    cfg["general"]["cycle_seconds"] = 1                     # no automatic change of pages while locked
    await asyncio.sleep(4)
    assert set(seen) == {"clock"} and not taps, seen
    L.change(cfg, {"enabled": False}, save)
    await until(lambda: seen[-1] == "chats")                # now it changes by itself
    loop.cancel()
    cfg["general"].update(cycle_seconds=0, start_screen="clock")
    screens.draw_gen = draw_gen


async def turned(m):
    """The display loop of main.py with a Tab5 that is turned: upright, all pages, back to landscape."""
    ns = main_py()
    loop = asyncio.create_task(ns["display_task"](d, cfg))
    await until(lambda: "cc_box" in A.DRAWN)
    r, u = M5.hal_axes
    for upright in (True, False, True):
        a = [0.0, 0.0, 0.1]
        axis, sign = r if upright else u
        a[axis] = 0.98 * sign
        M5.Imu.accel = tuple(a)
        await until(lambda: d.portrait == upright)
        await until(lambda: "cc_box" in A.DRAWN)
        assert (d.WIDTH, d.HEIGHT) == ((720, 1280) if upright else (1280, 720)) and screens.W == A.W == d.WIDTH
    loop.cancel()
    for page in screens.active_screens():
        draw(page)
    A.on_nav("chats")
    A.open_chat(m.chat_list()[0], True)
    draw("chats")
    press("h", "SIGNS", "€", "SIGNS", "DEL", "DEL")
    A.on_nav("chats")
    screens.turn(d, False)
    print("turned ok")


class Chip:
    """WiFi for wifi_manager: module network and WLAN in one"""
    STA_IF = AP_IF = PM_NONE = 0
    now = "Heimnetz"

    def WLAN(self, _which):
        return self

    def active(self, *_v):
        return True

    def config(self, *_a, **_k):
        return 0

    def isconnected(self):
        return bool(self.now)

    def ifconfig(self, *_v):
        return "192.0.2.7" if self.now else "0.0.0.0", "", "", ""

    def status(self, *_a):
        return 0

    def disconnect(self):
        self.now = None

    def connect(self, ssid, pw):
        self.now = ssid if pw == "garten12" else None

    def scan(self):
        return [(b"Garten", b"", 1, -70, 3, False), (b"\xff", b"", 1, -50, 3, False), (b"Offen", b"", 6, -60, 0, False)]


async def wifi():
    old, wifi_manager.network = wifi_manager.network, Chip()
    keep = dict(cfg["wifi"])
    draw("system")
    assert screens.touch("system", screens.WIFI_BTN[0] + 20, screens.WIFI_BTN[1] + 20, cfg) == "full"
    draw("system")
    await until(lambda: wifi_page.S["nets"])
    assert wifi_page.S["nets"] == [("Offen", -60, True), ("Garten", -70, False)], wifi_page.S["nets"]
    draw("system")
    assert screens.touch("system", 100, A.CON_Y + A.SET_ROW + 10, cfg) == "full"
    for k in "garten12":
        assert screens.key("system", k, cfg) is True
    draw("system")
    assert screens.key("system", "ENTER", cfg) is True
    await until(lambda: not wifi_page.S["busy"])
    assert wifi_page.S["note"][1] and config_store.load_config()["wifi"]["ssid"] == "Garten", wifi_page.S["note"]
    draw("system")
    screens.on_nav("system")
    cfg["wifi"].update(keep)
    save()
    wifi_manager.network = old


async def more(m):
    """Favourites, values, room, radio, way on the map"""
    key = {c["name"]: k for k, c in m.contacts.items()}
    weather, room = key["Wetter Dach"], key["Raum Nord"]
    assert b'"ok": true' in await api("POST", "/api/node", ('{"op": "favourite", "key": "%s", "on": true}' % weather).encode())
    assert m.contact_list()[0]["key"] == weather and b'"all": 5' in await api("GET", "/api/contacts?type=fav")
    A.on_nav("contacts")
    draw("contacts")
    A.S["contact"] = weather
    draw("contacts")
    assert A._open_values() == "full"
    await until(lambda: m.repeaters.session(weather)["tele"])
    assert m.repeaters.session(weather)["tele"][1][:2] == ("Temperature", "-2.5 °C"), m.repeaters.session(weather)["tele"]
    await until(lambda: not m.repeaters.session(weather)["busy"])
    draw("contacts")
    A._show_way(weather)
    draw("map")
    assert (await m.repeaters.login(room, "raum"))[0] and not m.can_write("d-" + room)
    A.open_chat("d-" + room)
    draw("chats")
    A.on_nav("node")
    assert A._open_radio() == "full"
    await until(lambda: m.stats.get("tele"))
    m.trend = [[-108, None], None, [-104, 2.5], [-106, 3.0]]
    draw("node")
    mesh.NEAR_MS = 600
    assert (await m.discover())[0]
    A.S["rad"]["tab"] = "near"
    draw("node")
    assert b'"RP-Turm"' in await api("GET", "/api/radio") and b"Raum Nord" in await api("GET", "/api/repeater?key=" + weather)
    A.on_nav("node")


async def main():
    draw("node")
    assert b'"ok": true' in await api("POST", "/api/app", ('{"node": {"host": "127.0.0.1", "port": %d}}' % PORT).encode())
    assert config_store.load_config()["app"]["node"]["port"] == PORT
    tasks = [asyncio.create_task(t) for t in app.tasks(cfg)]
    m = app.M
    await until(lambda: m.online, 15)
    assert len(m.contacts) == 5 and len(m.channels) == 3 and m.unread() == (7, 3), m.unread()
    ids = {m.chat_name(c): c for c in m.chat_list()}
    for page in screens.active_screens():
        draw(page)
        print(page, "ok")
    A.on_nav("chats")                      # leaves the map: its server is only simulated further down
    await locked()
    await turned(m)
    # new private channel on the display, then its QR code; keys of a USB keyboard
    A.on_nav("chats")
    A.start_new()
    draw("chats")
    for k in ("G", "r", "ü", "n", "ENTER"):
        assert screens.key("chats", k, cfg) is True, k
    await until(lambda: A.S["share"])
    draw("chats")
    assert m.chat_name(A.S["chat"]) == "Grün" and len(A._QR["rows"]) == 37
    assert screens.key("chats", "ESC", cfg) == "full" and screens.key("chats", "ESC", cfg) == "full"
    assert b'"qr"' in await api("POST", "/api/node", ('{"op": "channel_share", "id": "%s"}' % ids["#test"]).encode())
    # delete it, then add it again by its QR code (simulated camera)
    link = m.channel_link(m.created)
    A.open_chat(m.created)
    draw("chats")
    x, y, w, h = A.DEL_BTN
    assert screens.touch("chats", x + 9, y + 9, cfg) is True and screens.touch("chats", x + 9, y + 9, cfg) is True
    await until(lambda: not A.S["chat"] and "Grün" not in [c["name"] for c in m.channels.values()])
    cam = scanner.camera = fake_camera.Camera([None, "https://example.org", link])
    A.start_new()
    A.start_scan()
    draw("chats")
    await until(lambda: A.S["scan"]["state"] == "found")
    await until(lambda: not cam.on)
    draw("chats")
    assert screens.key("chats", "ENTER", cfg) is True
    await until(lambda: A.S["chat"])
    assert m.chat_name(A.S["chat"]) == "Grün"
    # the map, with tiles from a simulated server
    srv = await fake_tiles.start()
    tiles.SERVER[:] = [False, "127.0.0.1", srv.port, "/{z}/{y}/{x}.png"]
    A.on_nav("map")
    draw("map")
    await until(lambda: not tiles._WANT and tiles.CACHE)
    draw("map")
    assert A.VIEW["z"] == 11 and not tiles.STATE["error"], (A.VIEW, tiles.STATE)
    assert abs(tiles.km((52520000, 13405000), (52400000, 13060000)) - 26.9) < 0.3
    x, y = tiles.project(52520000, 13405000)
    assert abs(x * 4096 / (1 << 28) - 2200.5) < 0.1 and abs(y * 4096 / (1 << 28) - 1343.4) < 0.3, (x, y)
    # a contact by its QR code, then the own one
    key = bytes(range(32))
    cam.texts = [P.contact_link("Jürgen", P.hexs(key))]
    A.on_nav("contacts")
    A.start_scan("contact")
    draw("contacts")
    await until(lambda: A.S["scan"]["state"] == "found")
    assert screens.key("contacts", "ENTER", cfg) is True
    await until(lambda: A.S["contact"])
    draw("contacts")
    assert m.contacts[P.hexs(key)]["name"] == "Jürgen" and (await m.remove_contact(P.hexs(key)))[0]
    rep = next(k for k, c in m.contacts.items() if c["name"] == "RP-Turm")
    A.on_nav("contacts")
    A.S["contact"] = rep
    draw("contacts")
    A._manage()
    draw("contacts")
    for k in "geheim":
        assert screens.key("contacts", k, cfg) is True
    draw("contacts")
    assert screens.key("contacts", "ENTER", cfg) is True
    await until(lambda: m.repeaters.session(rep)["status"])
    draw("contacts")
    assert screens.key("contacts", "TAB", cfg) == "full"
    await until(lambda: not m.repeaters.session(rep)["busy"])
    for k in "neighbors":
        screens.key("contacts", k, cfg)
    screens.key("contacts", "ENTER", cfg)
    await until(lambda: "Alice: 2 min ago" in str(m.repeaters.session(rep)["log"]))
    draw("contacts")
    assert b'"role": "admin"' in await api("GET", "/api/repeater?key=" + rep)
    A.on_nav("contacts")
    A.S["share"] = "me"
    draw("contacts")
    assert b'"qr"' in await api("POST", "/api/node", b'{"op": "contact_share"}')
    A.on_nav("chats")
    A.open_chat(ids["#test"], True)
    draw("chats")
    press("h", "ö", "SIGNS", "€", "SIGNS", " ", "x", "WORD", "DONE")
    assert app.JOBS
    await until(lambda: m.store.chats[ids["#test"]]["msgs"][-1]["own"])
    assert m.store.chats[ids["#test"]]["msgs"][-1]["text"] == "Hö€", m.store.chats[ids["#test"]]["msgs"][-1]
    assert b'"ok": true' in await api("POST", "/api/send", ('{"id": "%s", "text": "Grüße 👍"}' % ids["Alice"]).encode())
    if P.cryptolib:
        await until(lambda: m.store.chats[ids["#test"]]["msgs"][-1].get("reps") == 2)
    x = m.store.chats[ids["Alice"]]["msgs"][-1]
    await until(lambda: x["status"] == "delivered")
    await until(lambda: m.store.chats[ids["Alice"]]["msgs"][-1]["text"] == "Echo: Grüße 👍")
    A.open_chat(ids["Alice"])
    draw("chats")
    for path in ("/api/mesh", "/api/chat?id=" + ids["Alice"], "/api/contacts?q=s%C3%BCd&type=1", "/api/app"):
        out = await api("GET", path)
        assert b"200" in out[:20], out[:80]
    assert "Süd".encode() in await api("GET", "/api/contacts?q=S%C3%9CD")
    for op in ('"op": "trace"', '"op": "channel_add", "name": "#neu"', '"op": "name", "name": "Küche"', '"op": "cli", "command": "ver"', '"op": "scope", "name": "de"'):
        out = await api("POST", "/api/node", ("{" + op + "}").encode())
        assert b'"ok": true' in out, out
    await more(m)
    await wifi()
    # settings of the node: the list, a typed one, one of the options; numbers without floats
    A.on_nav("node")
    A._open_settings()
    await until(lambda: not A.S["set"]["busy"])
    for tab in range(4):
        A.S["set"]["tab"] = tab
        draw("node")
    for t in A.N.table(m):
        A.S["set"].update(key=t[0], text=str(t[5]))
        draw("node")
    A.S["set"].update(key=None, tab=0)
    assert screens.touch("node", 300, A.SET_Y + A.SET_ROW + 20, cfg) == "full" and A.S["set"]["key"] == "position"
    A.S["set"]["text"] = "48.137154, -11.57612"
    assert screens.key("node", "ENTER", cfg) is True
    await until(lambda: A.S["set"]["key"] is None)
    assert m.info["pos"] == (48137154, -11576120), m.info["pos"]
    assert b'"ok": true' in await api("POST", "/api/node", b'{"op": "setting", "key": "freq", "value": "869.525"}')
    assert m.info["radio"] == (869525, 62500, 8, 8) and b'"value": "869.525"' in await api("GET", "/api/node")
    A.on_nav("node")
    for page in ("node", "contacts"):
        draw(page)
    print(m.notes[-1][1])
    m.store.flush()
    await m.store.compact()
    s = mesh_store.Store(DATA + "/messages.jsonl")
    await s.load()
    assert [y["text"] for y in s.chats[ids["Alice"]]["msgs"]] == [y["text"] for y in m.store.chats[ids["Alice"]]["msgs"]]
    m.configure("127.0.0.1", 1)
    await until(lambda: m.state == "lost")
    print(m.text)
    assert mesh_text.decode(b"a\xff\xc3\xa4b\xe2\x82") == "aäb" and mesh_text.shown("Ärger 👍🏽") == "Ärger (+1)"
    assert mesh_text.mentions("Bob: hi BÜRO!", ["büro"]) and not mesh_text.mentions("Bob: bürojob", ["Büro"])
    for t in tasks:
        t.cancel()

asyncio.run(main())
print("OK")
