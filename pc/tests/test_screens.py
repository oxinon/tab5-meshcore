"""Display (1280x720): draw all pages without errors; status bar; navigation; clock."""
import M5

import app_screens
import display as disp
import screens


def _draw_all(cfg):
    d = disp.Display()
    d.raise_errors = True
    out = {}
    for n in screens.active_screens():
        M5.Lcd.texts = []
        screens.draw_all(d, n, cfg)
        out[n] = list(M5.Lcd.texts)
    return out


def test_screen_list(demo):
    assert app_screens.ORDER == ["chats", "contacts", "map", "node"]
    assert screens.active_screens() == ["clock", "chats", "contacts", "map", "node", "system"]
    assert screens.cycle_screens() == ["clock", "chats", "contacts", "node", "system"]
    assert (app_screens.TOP, app_screens.NAV_Y, app_screens.W) == (screens.TOP, screens.NAV_Y, screens.W)


def test_draw_all_screens(demo):
    cfg, _ = demo
    texts = _draw_all(cfg)
    assert "network" not in texts
    assert any("SYSTEM" in t for t in texts["system"])
    assert any("Web UI" in t for t in texts["system"]) and any("LAN" in t for t in texts["system"])
    assert any("Free RAM" in t for t in texts["system"]) and any("NTP server" in t for t in texts["system"])
    for n, tx in texts.items():
        assert "TAB5 MESHCORE" in tx, n                          # Statusleiste
        assert "Chats" in tx and "Clock" in tx, n         # Navigation


def test_refresh_without_clear(demo):
    cfg, _ = demo
    d = disp.Display()
    d.raise_errors = True
    for n in screens.active_screens():
        screens.draw_screen(d, n, cfg, full=False)


def test_nav_hit(demo):
    names = screens.active_screens()
    for nm, (x, y, w, h) in screens._tabs():
        assert screens.nav_hit(x + w // 2, y + h // 2) == nm
    assert screens.nav_hit(640, 300) is None
    assert len(names) == len(screens._tabs())
    # the tabs are at the bottom of the picture and do not overlap
    tabs = screens._tabs()
    for (a, ba), (b, bb) in zip(tabs, tabs[1:]):
        assert ba[0] + ba[2] <= bb[0]
    assert all(b[1] >= screens.NAV_Y and b[1] + b[3] <= screens.H for _, b in tabs)


def test_clock_is_start_screen():
    import config_store
    assert screens.active_screens()[0] == "clock"
    assert config_store.DEFAULT_CONFIG["general"]["start_screen"] == "clock"
    d = disp.Display()
    d.raise_errors = True
    M5.Lcd.texts = []
    screens.draw_screen(d, "clock", {"general": {"show_seconds": True}})
    texts = list(M5.Lcd.texts)
    assert sum(1 for t in texts if t == ":") == 2          # HH:MM:SS, digits one by one
    assert any(", " in t and "." in t for t in texts)      # weekday, DD.MM.YYYY


def test_clock_digits_side_by_side():
    d = disp.Display()
    xs = []
    orig = d.text_centered
    d.text_centered = lambda t, x, y, *a, **k: (xs.append(x), orig(t, x, y, *a, **k))
    screens._draw_tabular(d, "12:34:56", 640, 296, disp.FG, 144)
    assert len(xs) == 8 and xs == sorted(xs) and len(set(xs)) == 8
    assert abs((xs[0] + xs[-1]) / 2 - 640) < 60


def test_huge_font_is_scaled():
    d = disp.Display()
    assert d._font(144)[0] == 144 and d._scale_for(144) == 2
    assert d._scale_for("small") == 1


def test_touch_on_system_pages_is_ignored(demo):
    assert screens.touch("clock", 300, 300, demo[0]) is False


def test_status_bar_icon_states(monkeypatch):
    """States for the WiFi and LAN symbols."""
    import screens
    assert screens.wifi_state({"mode": "sta", "ip": "192.0.2.51", "sta_ok": True}) == "sta"
    assert screens.wifi_state({"mode": "sta", "ip": "192.0.2.51", "sta_ok": False}) == "wait"
    assert screens.wifi_state({"mode": "ap", "ip": "192.168.4.1"}) == "ap"
    assert screens.wifi_state({"mode": "lan", "fallback": True}) == "ap"
    assert screens.wifi_state({"mode": None}) == "off"
    import eth
    monkeypatch.setitem(eth._state, "present", True)
    monkeypatch.setitem(eth._state, "enabled", True)
    monkeypatch.setitem(eth._state, "ip", "192.0.2.50")
    assert screens.lan_state() == "up"
    monkeypatch.setitem(eth._state, "ip", None)
    monkeypatch.setitem(eth._state, "link", True)
    assert screens.lan_state() == "link"
    monkeypatch.setitem(eth._state, "link", False)
    assert screens.lan_state() == "off"


def test_no_lan_module_no_icon(monkeypatch):
    """Tab5 without the LAN module (WiFi only): no LAN symbol, heartbeat "lan=none"."""
    import screens
    import eth
    monkeypatch.setitem(eth._state, "present", False)
    monkeypatch.setitem(eth._state, "ip", None)
    assert screens.lan_state() is None
    assert eth.brief() == "none" and not eth.present()


def test_button_role_like_corep4x():
    """Button area of the navigation as a colour role of its own."""
    import display as disp
    assert disp.resolve_theme({"preset": "standard"})["button"] == 0x1C1E22
    for pr in disp.THEME_PRESETS:
        r = disp.resolve_theme({"preset": pr})
        assert r["button"] != r["background"] and r["button"] != r["text"]
    light = disp.resolve_theme({"preset": "light"})
    assert light["button"] == disp.mix(light["background"], light["text"], disp._T_BUTTON)
    c = disp.resolve_theme({"preset": "custom", "background": "#000000", "text": "#FFFFFF", "button": ""})
    assert c["button"] == disp.mix(0, 0xFFFFFF, disp._T_BUTTON)                 # empty = automatic
    c = disp.resolve_theme({"preset": "custom", "background": "#000000", "text": "#FFFFFF", "button": "#123456"})
    assert c["button"] == 0x123456
    old = disp.resolve_theme({"preset": "custom", "background": "#000000", "text": "#FFFFFF"})
    assert old["button"] == disp.mix(0, 0xFFFFFF, disp._T_BUTTON)               # old setting without the role


ICONS = ("lan_icon", "wifi_icon", "bluetooth_icon", "battery_icon")


def test_symbols_keep_their_places(monkeypatch):
    """Without a battery the percentage jumps between 0 and 100: nothing may move."""
    places = []
    for name in ICONS:
        monkeypatch.setattr(screens, name, lambda d, x, y, *a, n=name: places.append((n, x, y)))
    monkeypatch.setattr(screens, "lan_state", lambda: "up")
    d, seen = disp.Display(), []
    for level in (100, 0, 57, None):
        monkeypatch.setattr(screens.hal, "battery", lambda: (level, None))
        places.clear()
        screens.status_bar(d, {}, "clock", force=True)
        seen.append(list(places))
    assert len(seen[0]) == len(ICONS) and all(s == seen[0] for s in seen)
    order = [n for n, x, y in sorted(seen[0], key=lambda p: p[1])]
    assert order == list(ICONS)
