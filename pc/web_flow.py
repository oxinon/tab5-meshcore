"""Web interface in a real browser against the simulated node (needs playwright and chromium). Starts everything itself.
Usage:  python3 pc/web_flow.py [folder for pictures]   (must end with OK)"""
import asyncio
import os
import re
import subprocess
import sys
import tempfile

from playwright.async_api import async_playwright

import fake_node

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = sys.argv[1] if len(sys.argv) > 1 else ""
B = "https://127.0.0.1:8469"


def _tile():
    """A grey map picture with an edge, 256 x 256"""
    import struct
    import zlib
    raw = b"".join(b"\0" + bytes([150 if y == 0 or x == 0 else 205 for x in range(256)]) for y in range(256))
    part = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 0, 0, 0, 0)) + part(b"IDAT", zlib.compress(raw)) + part(b"IEND", b"")


TILE = _tile()


async def flow(c, g, node, dialogs, errs):
    async def shot(name):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            await g.screenshot(path=os.path.join(SHOTS, name + ".png"))
    await g.goto(B + "/node")
    assert await g.is_visible("#n_host") and not await g.is_visible(".v_old")
    await g.wait_for_function("usbOk === false")                                    # no USB host on the PC
    await g.select_option("#n_via", "usb")
    assert await g.is_visible(".v_old") and await g.is_visible(".v_usb") and not await g.is_visible("#n_port")
    await g.click("button[onclick='saveNode()']")
    await g.wait_for_function("/USB-Buchse die Firmware bms6/.test(document.querySelector('#n_tab').textContent)", timeout=15000)
    await shot("node_usb")
    await g.select_option("#n_via", "bt")
    assert await g.is_visible(".v_btold") and await g.is_visible("#n_pin") and not await g.is_visible("#n_port") and not await g.is_visible(".v_usb")
    await g.click("#n_find")
    await g.wait_for_function("/Bluetooth braucht auf dem Tab5 die Firmware bms7/.test(document.querySelector('#b_msg').textContent)")
    await g.click("button[onclick='saveNode()']")
    await g.wait_for_function("/zuerst den Node suchen/.test(document.querySelector('#n_msg').textContent)")
    assert "400" in errs.pop()                                                      # refused, as intended
    # as if one had been found
    await g.evaluate("btNodes = [{addr: '01:02:03:04:05:06', type: 0, name: 'MeshCore-<b>Test', rssi: -58}]; btOk = true; showVia(); showNodes()")
    assert await g.inner_text("#n_bt") == "MeshCore-<b>Test (-58 dBm)"
    await g.fill("#n_pin", "246813")
    await shot("node_bluetooth")
    await g.click("button[onclick='saveNode()']")
    await g.wait_for_function("document.querySelector('#n_pin').placeholder === 'unverändert' && document.querySelector('#n_pin').value === ''")
    await g.wait_for_function("/bms7/.test(document.querySelector('#n_tab').textContent)", timeout=15000)
    await g.select_option("#n_via", "lan")
    await g.fill("#n_host", "127.0.0.1")
    await g.fill("#n_port", str(node.port))
    await g.click("button[onclick='saveNode()']")
    await g.wait_for_function("/Verbunden/.test(document.querySelector('#n_tab').textContent) && /Büro Node/.test(document.querySelector('#n_tab').textContent)", timeout=15000)
    assert "869,618 MHz" in await g.text_content("#n_tab")
    assert await g.inner_text("#t_state") == "Verbunden" and "869,618" in await g.inner_text("#t_radio") and "76 %" in await g.inner_text("#t_bat")
    await shot("node")
    # settings of the node
    await g.click("#s_open")
    await g.wait_for_function("document.querySelector('#set_name')?.value === 'Büro Node'")
    assert await g.input_value("#set_preset") == "869618,62500,8,8" and await g.input_value("#set_pin") == "" and await g.locator("#set_add_chat").count() == 0
    await g.locator("#s_form").scroll_into_view_if_needed()
    await g.evaluate("document.querySelector('#s_form').scrollIntoView()")
    await shot("settings")
    await g.click("#s_form button[type=submit]")
    await g.wait_for_function("/nichts geändert/.test(document.querySelector('#s_msg').textContent)")
    await g.select_option("#set_preset", label="Portugal 868")
    assert await g.input_value("#set_cr") == "6"
    await g.select_option("#set_sf", "9")
    assert await g.evaluate("document.querySelector('#set_preset').selectedOptions[0].text") == "eigene Werte"
    await g.fill("#set_position", "48.1, 11.5")
    await g.select_option("#set_auto_add", "1")
    n = len(dialogs)
    await g.click("#s_form button[type=submit]")
    await g.wait_for_function("document.querySelector('#set_add_chat') && /gespeichert/.test(document.querySelector('#s_msg').textContent)")
    assert node.radio_params == [869618, 62500, 9, 6] and tuple(node.pos) == (48100000, 11500000) and node.other[0] == 1 and len(dialogs) == n + 1
    await g.fill("#set_pin", "12")
    await g.click("#s_form button[type=submit]")
    await g.wait_for_function("/PIN muss 6 Ziffern/.test(document.querySelector('#s_msg').textContent)")
    await g.fill("#set_pin", "")
    await g.click("#set_clock")
    await g.wait_for_function("/Uhr des Nodes gestellt/.test(document.querySelector('#s_msg').textContent)")
    await g.select_option("#set_preset", label="EU/UK (Narrow)")
    await g.click("#s_form button[type=submit]")
    await g.wait_for_function("/^Auf dem Node gespeichert/.test(document.querySelector('#s_msg').textContent)")
    assert node.radio_params == [869618, 62500, 8, 8]
    left = re.findall(r"\b(?:the|with|which|contacts|messages|from)\b", await g.inner_text("#s_form"), re.I)
    assert not left, left
    await g.set_viewport_size({"width": 390, "height": 840})
    assert await g.evaluate("document.documentElement.scrollWidth") <= 391
    await shot("msettings")
    await g.set_viewport_size({"width": 1300, "height": 950})
    # channel: add, show key, delete
    await g.click("#ch_join")
    await g.fill("#ch_name", "#hafen")
    await g.click("button[onclick='addChannel()']")
    await g.wait_for_function("/#hafen/.test(document.querySelector('#ch_tab').textContent)")
    row = g.locator("#ch_tab .crow", has_text="#hafen")
    await row.get_by_role("button", name="Schlüssel zeigen").click()
    await g.wait_for_function("(k => document.querySelector('#ch_tab').textContent.includes(k))('%s')" % fake_node.name_key("#hafen").hex())
    await row.get_by_role("button", name="Löschen").click()
    await g.wait_for_function("!/#hafen/.test(document.querySelector('#ch_tab').textContent)")
    assert "#hafen" in dialogs[-1] and 2 not in node.channels
    await g.fill("#cli", "ver")
    await g.press("#cli", "Enter")
    await g.wait_for_function("/v1.19.0/.test(document.querySelector('#cli_out').textContent)")      # not "1,19"
    await g.click("button[onclick*='trace']")
    await g.wait_for_function("/Trace: a2/.test(document.querySelector('#a_msg').textContent)")
    # radio
    await g.wait_for_function("/Grundrauschen-108 dBm/.test(document.querySelector('#f_tab').textContent)", timeout=8000)
    await g.click("#f_find")
    await g.wait_for_function("/2 gefunden/.test(document.querySelector('#f_msg').textContent)", timeout=20000)
    assert "RP-Turm" in await g.inner_text("#f_near") and "9,5 hier, 6,3 dort" in await g.inner_text("#f_near")
    assert "2087" in await g.inner_text("#t_pack") and "5 von 350" in await g.inner_text("#t_mem")
    await g.evaluate("scrollTo(0, 0)")
    await shot("radio")
    # new private channel with its QR code
    await g.goto(B + "/")
    await g.click("[data-new]")
    await g.fill("#sh_name", "Grillen & Chillen")
    await shot("new_channel")
    await g.click("#sh_ok")
    await g.wait_for_selector("#sh_qr")
    slot, (name, chan_key) = [(s, x) for s, x in node.channels.items() if x[0] == "Grillen & Chillen"][0]
    assert await g.inner_text("#sh_link") == "meshcore://channel/add?name=Grillen%20%26%20Chillen&secret=" + chan_key.hex()
    assert chan_key != fake_node.name_key(name)
    await shot("qr")
    await g.click("dialog button.primary")
    await g.click("#m_list button:has-text('Public')")
    await g.click("#m_menu summary")
    await g.click("#m_qr")
    await g.wait_for_function("/name=Public&secret=8b3387e9c5cdea6ac9e5edbaa115cd72$/.test(document.querySelector('#sh_link')?.textContent)")
    await g.click("dialog button.primary")
    await g.click("[data-new]")
    await g.fill("#sh_name", "Test")
    await g.check("#sh_open")
    await g.click("#sh_ok")
    await g.wait_for_function("/gibt es schon/.test(document.querySelector('#sh_msg').textContent)")
    # delete the channel in its conversation
    await g.goto(B + "/")
    await g.click("#m_list button:has-text('Alice')")
    await g.wait_for_selector("#m_menu:visible")
    await g.click("#m_menu summary")
    await g.wait_for_selector("#m_del:visible")
    assert not await g.is_visible("#m_cdel")
    await g.click("#m_list button:has-text('Grillen')")
    await g.wait_for_function("document.querySelector('#m_name').textContent.includes('Grillen')")
    await g.click("#m_menu summary")
    await g.wait_for_selector("#m_cdel:visible")
    await shot("channel_buttons")
    await g.click("#m_cdel")
    await g.wait_for_function("!document.querySelector('#m_list').textContent.includes('Grillen')")
    assert "Grillen" in dialogs[-1] and slot not in node.channels and not await g.is_visible("#m_menu")
    # messages
    await g.goto(B + "/")
    await g.click("#m_list button:has-text('Public')")
    await g.wait_for_function("/Grüße aus Südstadt, schöne Feiertage 👍/.test(document.querySelector('#m_msgs').textContent)")
    node.incoming(node.channel(0, "<img src=x onerror=alert(1)>: The node is <b>not</b> Connected 1.5", 0))
    await g.wait_for_function("/<b>not<.b> Connected 1.5/.test(document.querySelector('#m_msgs').textContent)")      # shown as text, not translated
    # web addresses become links, everything else stays text
    node.incoming(node.channel(0, 'Bastler: https://example.org/a?b=1&c="><img src=x onerror=alert(1)>, javascript:alert(1)', 0))
    await g.wait_for_function("document.querySelectorAll('#m_msgs a').length === 1")
    assert await g.get_attribute("#m_msgs a", "href") == "https://example.org/a?b=1&c=" and await g.locator("#m_msgs img").count() == 0
    assert await g.locator(".mday").count() >= 1
    await g.fill("#m_text", "Moin aus dem Browser")
    await g.press("#m_text", "Enter")
    await g.wait_for_function("/gesendet, 2 Repeater/.test(document.querySelector('.mmsg.own:last-child')?.textContent)")
    assert node.sent[-1] == ("channel", 0, "Moin aus dem Browser")
    await g.fill("#m_text", "ä" * 80)
    assert await g.is_disabled("#m_send") and (await g.inner_text("#m_left")).startswith("-")
    await g.fill("#m_text", "")
    await g.click(".mmsg [data-name='Bergfunk']")
    assert await g.input_value("#m_text") == "@[Bergfunk] "
    await shot("chat")
    await g.goto(B + "/contacts")
    await g.wait_for_function("document.querySelectorAll('#c_tab .crow').length === 5")
    await g.fill("#c_q", "süd")
    await g.wait_for_function("document.querySelectorAll('#c_tab .crow').length === 1")
    await shot("contacts")
    # favourites
    await g.fill("#c_q", "")
    await g.click("#c_tab .crow:has-text('Wetter') [data-fav]")
    await g.wait_for_function("/Wetter/.test(document.querySelector('#c_tab .crow').textContent) && document.querySelector('[data-fav]').textContent === '★'")
    assert node.flags[4] == 1
    await g.select_option("#c_type", "fav")
    await g.wait_for_function("document.querySelectorAll('#c_tab .crow').length === 1")
    await g.click("[data-rkey]")
    await g.click("#r_values")
    await g.wait_for_function("/Luftfeuchte \\(2\\)45.5 %/.test(document.querySelector('#r_tele').textContent)", timeout=8000)
    assert "RP-Turm" in await g.inner_text("#r_way")
    await shot("values")
    await g.click("#c_tab [data-fav]")
    await g.wait_for_function("document.querySelectorAll('#c_tab .crow').length === 0")
    await g.select_option("#c_type", "0")
    # repeater: login, status, console
    await g.click("#c_tab .crow:has-text('RP-Turm') [data-rkey]")
    await g.fill("#r_pw", "geheim")
    await g.press("#r_pw", "Enter")
    await g.wait_for_function("!document.querySelector('#r_con').hidden && !document.querySelector('#r_in').hidden", timeout=8000)
    assert await g.input_value("#r_pw") == ""
    await g.wait_for_function("!document.querySelector('[data-rep=status]').disabled")
    await g.click("[data-rep=status]")
    await g.wait_for_function("/Akku4.01 V/.test(document.querySelector('#r_tab').textContent)", timeout=8000)
    await g.wait_for_function("!document.querySelector('[data-rep=neighbors]').disabled")
    await g.click("[data-rep=neighbors]")
    await g.wait_for_function("/Alice: 2 min ago/.test(document.querySelector('#r_log').textContent)", timeout=8000)
    await g.wait_for_function("!document.querySelector('[data-rep=status]').disabled")
    await g.fill("#r_text", "get radio")
    await g.press("#r_text", "Enter")
    await g.wait_for_function("/869.618,62.5,8,8/.test(document.querySelector('#r_log').textContent)", timeout=8000)
    await g.wait_for_function("!document.querySelector('[data-rep=status]').disabled")
    await shot("repeater")
    n = len(dialogs)
    await g.fill("#r_text", "reboot")
    await g.press("#r_text", "Enter")
    await g.wait_for_function("/auf diesen Befehl kommt keine Antwort/.test(document.querySelector('#r_msg').textContent)", timeout=8000)
    assert len(dialogs) == n + 1 and node.remote[-1] == "reboot"
    await g.click("#r_out")
    await g.wait_for_function("!document.querySelector('#r_login').hidden", timeout=8000)
    await g.fill("#c_q", "süd")
    await g.wait_for_function("document.querySelectorAll('#c_tab .crow').length === 1")
    await g.click("#c_me")
    await g.wait_for_function("/^meshcore:\\/\\/contact\\/add\\?name=.*&public_key=[0-9a-f]{64}&type=1$/.test(document.querySelector('#sh_link')?.textContent)")
    await shot("me")
    own = await g.inner_text("#sh_link")
    await g.click("dialog button.primary")
    await g.click("#c_add")
    await g.press("#sh_url", "Escape")
    await g.wait_for_function("!document.querySelector('dialog')")
    await g.click("#c_add")
    await g.fill("#sh_url", own)
    await g.click("#sh_ok")
    await g.wait_for_function("/eigener Node/.test(document.querySelector('#sh_msg').textContent)")
    await g.fill("#sh_url", "meshcore://contact/add?name=J%C3%BCrgen&public_key=" + "5a" * 32 + "&type=1")
    await shot("add_contact")
    await g.click("#sh_ok")
    await g.wait_for_function("/Jürgen/.test(document.querySelector('#c_tab').textContent)")
    assert list(node.keys.values()) == [b"\x5a" * 32]
    for i in node.keys:
        del node.contacts[i]
    await g.click("#c_tab .crow:has-text('Süd') [data-rkey]")
    await g.click("#r_write")
    await g.wait_for_function("/Mast noch größere/.test(document.querySelector('#m_msgs').textContent)")
    await g.fill("#m_text", "Bringe ich mit")
    await g.click("#m_send")
    await g.wait_for_function("/zugestellt \\(2 Hops, 420 ms\\)/.test(document.querySelector('.mmsg.own:last-child')?.textContent)", timeout=8000)
    node.ack_after = None
    await g.fill("#m_text", "noch da?")
    await g.click("#m_send")
    await g.click("[data-again]", timeout=8000)
    await g.wait_for_function("document.querySelectorAll('.mmsg.own').length === 2")
    await g.click("#m_menu summary")
    await g.click("#m_del")
    await g.wait_for_function("document.querySelector('#m_msgs').textContent === ''")
    # map: the pictures come from the test, not from the internet
    asked = []

    async def tile(r):
        asked.append(r.request)
        await r.fulfill(content_type="image/png", body=TILE)
    await c.route("https://sgx.geodatenzentrum.de/**", tile)
    await g.goto(B + "/contacts")
    await g.click("#c_tab .crow:has-text('Wetter') [data-rkey]")
    await g.click("#r_map:visible")
    await g.wait_for_selector("#m_info:visible")
    await g.wait_for_function("MAP.sel && MAP.way && MAP.loaded > 3")
    assert "RP-Turm" in await g.inner_text("#m_info") and "km" in await g.inner_text("#m_info") and "Sensor" in await g.inner_text("#m_info")
    assert len(await g.evaluate("MAP.way.points")) == 5
    assert all("referer" not in x.headers and "cookie" not in x.headers and "/WEBMERCATOR/" in x.url for x in asked)
    box, z = await g.locator("#map").bounding_box(), await g.evaluate("MAP.z")

    async def at(name):                     # place of a marker on the screen
        p = await g.evaluate("n => { const c = $('map'), r = c.getBoundingClientRect(), p = MAP.screen(MAP.points().find(x => x.name === n).p); return [r.left + p[0], r.top + p[1]]; }", name)
        return p
    await g.click("#m_all")
    await g.wait_for_timeout(200)
    await g.mouse.click(*await at("Alice"))
    await g.wait_for_function("/Alice/.test($('m_info').textContent) && MAP.way")
    a = await at("Alice")
    await g.mouse.move(box["x"] + 300, box["y"] + 200)
    await g.mouse.down()
    await g.mouse.move(box["x"] + 400, box["y"] + 250, steps=5)
    await g.mouse.up()
    b = await at("Alice")
    assert abs(b[0] - a[0] - 100) < 2 and abs(b[1] - a[1] - 50) < 2 and "Alice" in await g.inner_text("#m_info")      # moved, still selected
    z = await g.evaluate("MAP.z")
    await g.mouse.move(*b)
    await g.mouse.wheel(0, -300)
    await g.wait_for_function("z => MAP.z > z + .9", arg=z)
    e = await at("Alice")
    assert abs(e[0] - b[0]) < 2 and abs(e[1] - b[1]) < 2                    # the place under the mouse stays
    await g.click("[data-type='1']")
    assert not await g.evaluate("MAP.points().some(x => x.type === 1)")
    await g.click("[data-type='1']")
    await g.click("#m_me")
    await g.wait_for_timeout(300)
    await g.mouse.click(*await at("Büro Node"))
    await g.wait_for_function("/Dieser Node/.test($('m_info').textContent)")
    await shot("map")
    await g.focus("#map")
    await g.press("#map", "Escape")
    assert await g.is_hidden("#m_info")
    for p in ("/", "/contacts", "/map", "/node"):
        await g.set_viewport_size({"width": 390, "height": 840})
        await g.goto(B + p)
        await g.wait_for_timeout(700)
        assert await g.evaluate("document.documentElement.scrollWidth") <= 391, p
        for y in (0, 99999):                                                # header and bar stay on the screen, wherever the page is
            await g.evaluate("y => scrollTo(0, y)", y)
            r = await g.evaluate("[document.querySelector('.v2-tabs').getBoundingClientRect().bottom, document.querySelector('.v2-head').getBoundingClientRect().top]")
            assert abs(r[0] - 840) < 2 and abs(r[1]) < 2, (p, y, r)
        await g.evaluate("scrollTo(0, 0)")
        await shot("m" + (p[1:] or "chat"))
        row = {"/": "#m_list [data-id]", "/contacts": "#c_tab [data-rkey]"}.get(p)
        if row:                                                             # the open entry replaces the list, "back" returns to it
            await g.locator(row).first.click()
            await g.wait_for_selector(".view .vhead b:visible")
            assert not await g.locator(row).first.is_visible() and (await g.locator(".view .vhead b").inner_text()).strip()
            await g.wait_for_timeout(400)
            assert await g.evaluate("document.documentElement.scrollWidth") <= 391, p
            await shot("mopen" + (p[1:] or "chat"))
            await g.go_back()
            await g.wait_for_selector(row)
            assert g.url == B + p
            await g.locator(row).first.click()
            await g.click(".vback:visible")
            await g.wait_for_selector(row)
    await g.set_viewport_size({"width": 1300, "height": 950})
    # brightness and volume, display lock
    await g.goto(B + "/system")
    await g.wait_for_function("document.querySelector('#v_brightness_val').textContent === '50 %'")
    await g.locator("#v_volume").focus()
    await g.press("#v_volume", "Home")
    await g.wait_for_function("/Gespeichert/.test(document.querySelector('#v_msg').textContent)")
    assert await g.inner_text("#v_volume_val") == "0 %"
    assert (await (await c.request.get(B + "/api/levels")).json())["volume"] == 0
    await g.wait_for_function("document.querySelector('#k_min').value === '5'")
    await g.locator("#v_msg").scroll_into_view_if_needed()
    await shot("levels")
    save, msg = "button[onclick='saveLock()']", "document.querySelector('#k_msg').textContent"
    await g.check("#k_on")
    await g.fill("#k_pin", "2468")
    await g.click(save)
    await g.wait_for_function("/PINs sind nicht gleich/.test(%s)" % msg)
    await g.fill("#k_pin2", "2468")
    await g.fill("#k_min", "3")
    await g.click(save)
    await g.wait_for_function("/Gespeichert/.test(%s)" % msg)
    assert await g.input_value("#k_pin") == "" and "an" in await g.inner_text("#k_badge")
    await g.reload()
    await g.wait_for_function("document.querySelector('#k_min').value === '3' && document.querySelector('#k_on').checked")
    await g.locator("#k_badge").scroll_into_view_if_needed()
    await shot("lock")
    assert not re.search(r"\b(?:the|lock|repeat)\b", await g.evaluate("document.querySelector('#k_on').closest('.card').innerText"), re.I)
    for p in ("/", "/contacts", "/map", "/node", "/system"):                        # everything translated?
        await g.goto(B + p)
        await g.wait_for_timeout(500)
        text = await g.inner_text("main")
        found = re.findall(r"\b(?:the|with|please|address|messages|channel)\b", text, re.I)
        assert not [x for x in found if x.lower() != "messages"] or p == "/system" or p == "/", (p, found)


async def main():
    node = await fake_node.FakeNode().start()
    fake_node.demo_messages(node)
    data = tempfile.mkdtemp()
    log = open(os.path.join(data, "log"), "w+")
    srv = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "run_pc.py"), "--port", "8129", "--https-port", "8469", "--data", data], stdout=log, stderr=log)
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            log.flush()
            m = re.search(r"Login: (\S+) / (\S+)", open(log.name).read())
            if m:
                break
        errs, dialogs = [], []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            c = await b.new_context(ignore_https_errors=True, locale="de-DE", viewport={"width": 1300, "height": 950})
            r = await c.request.post(B + "/api/login", data={"user": m.group(1), "password": m.group(2)})
            assert r.ok
            r = await c.request.post(B + "/api/password", data={"current": m.group(2), "user": "admin", "password": "test-password-1"})
            assert r.ok, await r.text()
            await c.request.post(B + "/api/login", data={"user": "admin", "password": "test-password-1"})
            g = await c.new_page()
            g.set_default_timeout(6000)
            g.on("pageerror", lambda e: errs.append(str(e)))
            g.on("console", lambda x: errs.append(x.text) if x.type == "error" else None)

            async def dialog(x):
                dialogs.append(x.message)
                await x.accept()
            g.on("dialog", dialog)
            await flow(c, g, node, dialogs, errs)
            await b.close()
        assert not errs, errs
        print("OK")
    finally:
        srv.terminate()
        await node.stop()

asyncio.run(main())
