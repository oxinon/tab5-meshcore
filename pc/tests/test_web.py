"""Web server (system part): login, HTTPS redirect, pages with navigation, static files,
settings without secrets, colour scheme, logo, clock and display."""
import gzip
import json
import os
import re
import struct

import app
import app_info
import webserver
from conftest import TEST_PASSWORD, TEST_USER, session_cookie
from helpers import request


def test_open_read_api(demo):
    st, head, body = request("GET", "/api/data", secure=False)
    d = json.loads(body)
    assert st == 200 and d["schema"] == app_info.SLUG + ".data/1"
    assert d["state"]["kind"] in ("ok", "warn", "info", "bad") and set(d["state"]) == {"kind", "text"} and "node" not in d


def test_everything_else_needs_login(demo):
    for method, path in (("GET", "/"), ("GET", "/system"), ("GET", "/api/status"),
                         ("GET", "/api/config"), ("GET", "/api/app"), ("POST", "/api/app"), ("POST", "/api/restart")):
        st, head, _ = request(method, path, body={} if method == "POST" else None)
        assert st in (302, 401), (path, st)
        if method == "GET" and not path.startswith("/api/"):
            assert "Location: /login?next=" in head


def test_login_flow_and_must_change(demo):
    import auth
    auth._auth = auth._make("admin", "initial-pw-1", "initial-pw-1")       # initial password as after the start
    st, head, body = request("POST", "/api/login", body={"user": "admin", "password": "falsch"})
    assert st == 401
    st, head, body = request("POST", "/api/login", body={"user": "admin", "password": "initial-pw-1"})
    assert st == 200 and json.loads(body)["must_change"] is True
    ck = "Cookie: " + re.search(r"Set-Cookie: ([^;\r]+)", head).group(1) + "\r\n"
    st, head, _ = request("GET", "/", ck)
    assert st == 302 and "/login?change=1" in head                       # own password first
    st, _, body = request("POST", "/api/password", ck, {"current": "initial-pw-1", "user": "chef", "password": "eigenes-pw-1"})
    assert st == 200 and json.loads(body)["user"] == "chef"
    st, _, body = request("GET", "/", ck)
    assert st == 200 and b"<html" in body


def test_https_redirect_and_foreign_origin(demo):
    webserver.HTTPS.update(active=True, port=443)
    st, head, _ = request("GET", "/system?x=1", secure=False)
    assert st == 301 and "Location: https://dev.local/system?x=1" in head
    st, _, _ = request("GET", "/api/data", secure=False)                 # Lese-API bleibt per http offen
    assert st == 200
    st, _, body = request("POST", "/api/app", session_cookie() + "Origin: https://evil.example\r\n", {"node": {}})
    assert st == 403


def test_pages_have_navigation_and_numbers(demo):
    ck = session_cookie()
    keys = [p["key"] for p in webserver.pages()]
    assert keys[-1] == "SYSTEM" and keys[:len(app.PAGES)] == [p["key"] for p in app.PAGES]
    for i, p in enumerate(webserver.pages()):
        st, head, body = request("GET", p["path"], ck)
        html = body.decode()
        assert st == 200, p["path"]
        assert "__" not in re.sub(r"__init__|__file__", "", html.split("<main")[0]), "placeholder left"
        assert '<span class="pn" data-noi18n>{} &middot; </span>'.format(i + 1) in html
        assert html.count('aria-current="page"') == 3                      # header, menu, bar of narrow windows
        for q in webserver.pages():
            assert 'href="{}"'.format(q["path"]) in html
        assert app_info.NAME in html and app_info.TITLE in html
    st, head, body = request("GET", "/system", ck + 'If-None-Match: {}\r\n'.format(re.search(r"ETag: (\S+)", head).group(1)))
    assert st in (200, 304)


def test_login_page_filled(demo):
    st, _, body = request("GET", "/login", secure=False)
    assert st == 200 and b"__" not in body.replace(b"__init__", b"")
    assert app_info.NAME.encode() in body


def test_static_assets_versioned_and_gzip(demo, tmp_path, monkeypatch):
    """Pages append ?v=<mark>; such files can be cached permanently, .gz is preferred."""
    v = webserver.asset_version()
    st, _, body = request("GET", "/", session_cookie())
    for url in re.findall(rb'(?:href|src)="(/static/[^"]+)"', body):
        assert b"?v=" + v.encode() in url, url
    st, head, _ = request("GET", "/static/hub.css?v=" + v, secure=False)
    assert st == 200 and "immutable" in head and "ETag" not in head
    st, head, _ = request("GET", "/static/hub.css", secure=False)
    assert st == 200 and "no-cache" in head and "ETag" in head
    st, _, _ = request("GET", "/static/../config_store.py", secure=False)
    assert st == 404
    web = tmp_path / "web"
    (web / "static").mkdir(parents=True)
    src = b"body { color: red; }\n" * 200
    (web / "static" / "x.css").write_bytes(src)
    (web / "static" / "x.css.gz").write_bytes(gzip.compress(src))
    monkeypatch.setattr(webserver, "WEB_DIR", str(web))
    st, head, body = request("GET", "/static/x.css?v=1", "Accept-Encoding: gzip, br\r\n", secure=False)
    assert st == 200 and "Content-Encoding: gzip" in head and gzip.decompress(body) == src
    st, head, body = request("GET", "/static/x.css?v=1", secure=False)
    assert st == 200 and "Content-Encoding" not in head and body == src


def test_status_payload(demo):
    st, _, body = request("GET", "/api/status", session_cookie())
    d = json.loads(body)
    assert st == 200 and d["fw_version"] == app_info.fw_version() and d["board"] == "Tab5"
    assert d["app"]["state"]["kind"] in ("ok", "warn", "bad", "info")
    assert d["screens"][0] == "clock" and d["screens"][-1] == "system" and "network" not in d["screens"]
    assert "lan" in d["net"] and "perf" in d


def test_api_config_never_returns_secrets(demo):
    cfg, _ = demo
    cfg["wifi"]["password"] = "wlan-geheim-1"
    cfg["ap"]["password"] = "ap-geheim-12"
    ck = session_cookie()
    st, _, body = request("GET", "/api/config", ck)
    txt = body.decode()
    assert st == 200 and "wlan-geheim-1" not in txt and "ap-geheim-12" not in txt
    d = json.loads(body)
    assert d["wifi"]["password_set"] is True and "password" not in d["ap"]
    d["general"]["name"] = "Halle 3"
    d["ap"]["password"] = "neues-ap-pw-9"
    st, _, body = request("POST", "/api/config", ck, d)
    assert st == 200, body
    assert "neues-ap-pw-9" not in body.decode()
    assert cfg["general"]["name"] == "Halle 3" and cfg["ap"]["password"] == "neues-ap-pw-9"
    assert cfg["wifi"]["password"] == "wlan-geheim-1"
    assert "password_set" not in json.dumps(cfg)


def test_general_settings_validated(demo):
    cfg, _ = demo
    ck = session_cookie()
    c = json.loads(request("GET", "/api/config", ck)[2])
    c["general"].update(utc_offset=5.5, cycle_seconds=10, start_screen="chats", name="  x  ")
    c["time"]["ntp_server"] = " 192.168.1.10 "
    st, _, body = request("POST", "/api/config", ck, c)
    assert st == 200, body
    assert cfg["general"]["utc_offset"] == 5.5 and cfg["general"]["start_screen"] == "chats"
    assert cfg["general"]["name"] == "x" and cfg["time"]["ntp_server"] == "192.168.1.10"
    import ntp_clock
    ntp_clock.configure(cfg)
    assert ntp_clock.server() == "192.168.1.10"
    c["general"]["utc_offset"] = 20
    assert request("POST", "/api/config", ck, c)[0] == 400
    c["general"].update(utc_offset=1, start_screen="gibtsnicht")
    assert request("POST", "/api/config", ck, c)[0] == 200 and cfg["general"]["start_screen"] == "clock"


def test_unknown_keys_are_dropped_on_save(demo):
    """config_store drops keys that are not in the defaults."""
    cfg, _ = demo
    ck = session_cookie()
    c = json.loads(request("GET", "/api/config", ck)[2])
    c["general"]["erfunden"] = 1
    c["neu"] = {"a": 1}
    assert request("POST", "/api/config", ck, c)[0] == 200
    assert "erfunden" not in cfg["general"] and "neu" not in cfg


def test_display_theme(demo):
    import display as disp
    cfg, _ = demo
    ck = session_cookie()
    st, _, body = request("GET", "/api/display-themes", ck)
    d = json.loads(body)
    assert st == 200 and set(d["presets"]) >= {"standard", "light", "night", "terminal", "contrast", "oxinon"}
    c = json.loads(request("GET", "/api/config", ck)[2])
    c["display"]["theme"] = {"preset": "custom", "background": "#102030", "text": "#ffffff", "text_dim": "",
                             "text_faint": "", "accent": "#C9A15A", "good": "#00FF00", "warning": "#F5B942",
                             "alarm": "#FF0000", "junk": 1}
    st, _, body = request("POST", "/api/config", ck, c)
    assert st == 200, body
    th = cfg["display"]["theme"]
    assert th["background"] == "#102030" and th["text"] == "#FFFFFF" and "junk" not in th
    assert disp.set_theme(th) and disp.themed(disp.BLACK) == 0x102030
    disp.set_theme({"preset": "standard"})
    c["display"]["theme"] = {"preset": "custom", "background": "blau"}
    st, _, body = request("POST", "/api/config", ck, c)
    assert st == 400 and b"not a colour" in body


def _bmp(w, h, rgb=(200, 160, 90)):
    """Small 24 bit BMP as from the browser (makeBmp in system.html)."""
    rb = (w * 3 + 3) & ~3
    size = 54 + rb * h
    hdr = b"BM" + struct.pack("<IHHI", size, 0, 0, 54) + struct.pack("<iiiHHIIiiII", 40, w, h, 1, 24, 0, rb * h,
                                                                       2835, 2835, 0, 0)
    row = bytes(rgb[::-1]) * w + b"\0" * (rb - w * 3)
    return hdr + row * h


def test_logo_upload_and_delete(demo, tmp_path):
    import logo
    v0 = logo.VERSION
    st, _, body = request("POST", "/api/logo", "", _bmp(40, 20))
    assert st == 401 and not (tmp_path / "logo.bmp").exists()
    ck = session_cookie()
    st, _, body = request("POST", "/api/logo", ck, _bmp(120, 40))
    d = json.loads(body)
    assert st == 200 and d["ok"] and (d["w"], d["h"]) == (120, 40)
    assert logo.VERSION > v0 and logo.info_cached()["w"] == 120
    st, _, body = request("GET", "/logo.bmp", ck)
    assert st == 200 and body[:2] == b"BM"
    st, _, body = request("POST", "/api/logo", ck, _bmp(900, 40))      # too wide (max. 800)
    assert st == 400 and logo.info()["w"] == 120                       # the old logo stays
    st, _, body = request("POST", "/api/logo-delete", ck, {})
    assert st == 200 and not (tmp_path / "logo.bmp").exists() and logo.info_cached() is None


def test_included_logo_until_the_user_uploads_one(demo, tmp_path, monkeypatch):
    import logo
    monkeypatch.setattr(logo, "DEFAULT", os.path.join(webserver.WEB_DIR, "default-logo.lgp"))
    monkeypatch.setattr(logo, "_default", None)
    logo.changed()
    ck = session_cookie()
    d = json.loads(request("GET", "/api/logo", ck)[2])
    assert d["present"] and d["included"] and (d["w"], d["h"]) == (627, 140)
    st, _, body = request("GET", "/logo.bmp", ck)
    assert st == 200 and body[:2] == b"BM" and len(body) == d["bytes"]
    assert not (tmp_path / "logo.bmp").exists()                        # takes no room in the flash
    for bg in (0, 0x101418):                                           # drawn by the firmware and in Python
        for mode in ("auto", "python"):
            assert logo.draw(__import__("M5").Lcd, 0, 0, mode, None, bg)
    assert request("POST", "/api/logo", ck, _bmp(120, 40))[0] == 200
    d = json.loads(request("GET", "/api/logo", ck)[2])
    assert d["w"] == 120 and not d["included"]
    assert request("POST", "/api/logo-delete", ck, {})[0] == 200
    assert json.loads(request("GET", "/api/logo", ck)[2])["included"]
    logo.changed()


def test_new_logo_when_both_do_not_fit(demo, tmp_path, monkeypatch):
    import logo
    ck = session_cookie()
    assert request("POST", "/api/logo", ck, _bmp(120, 40))[0] == 200
    size = len(_bmp(120, 40))
    monkeypatch.setattr(webserver.os, "statvfs", lambda p: (1, 1, 0, 16384 + 100), raising=False)
    st, _, body = request("POST", "/api/logo", ck, _bmp(200, 40))      # does not even fit without the old one
    assert st == 400 and "Not enough" in json.loads(body)["msg"] and logo.info()["w"] == 120
    st, _, body = request("POST", "/api/logo", ck, _bmp(100, 40))      # fits after removing the old one
    assert st == 200 and logo.info()["w"] == 100 and size > len(_bmp(100, 40))
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_time_from_browser(demo):
    st, _, body = request("POST", "/api/time", session_cookie(), {"unix_ms": 1000})
    assert st == 400
    import time
    st, _, body = request("POST", "/api/time", session_cookie(), {"unix_ms": int(time.time() * 1000)})
    assert st == 200 and json.loads(body)["ok"]


def test_unknown_route_404(demo):
    assert request("GET", "/gibtsnicht", session_cookie())[0] == 404
    assert TEST_USER and TEST_PASSWORD


def test_web_dir_with_romfs(monkeypatch):
    """Modules from /rom (ROMFS): web files still from /flash/web."""
    monkeypatch.setitem(webserver.__dict__, "__file__", "/rom/webserver.mpy")
    assert webserver._base_dir() == "/flash"
    monkeypatch.setitem(webserver.__dict__, "__file__", "/flash/webserver.mpy")
    assert webserver._base_dir() == "/flash"


def test_lan_pins_up_to_54_tab5(demo):
    """Tab5 (ESP32-P4): LAN at CS 52 / INT 51. A limit of 48 in the browser changed the pins silently."""
    src = open(webserver.WEB_DIR + "/system.html").read()
    assert "Math.min(54, v)" in src and "Math.min(48, v)" not in src
    ck = session_cookie()
    c = json.loads(request("GET", "/api/config", ck)[2])
    c = c.get("config", c)
    c["lan"].update(cs=52, rst=48, int=51)
    st, _, body = request("POST", "/api/config", ck, c)
    assert st == 200, body
    assert webserver.CFG["lan"]["cs"] == 52 and webserver.CFG["lan"]["int"] == 51
