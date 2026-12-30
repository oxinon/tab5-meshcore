"""What is drawn step by step must look exactly like the page drawn at once: no remains, and nothing lights up in between."""
import M5
import pytest

import app_screens as A
import display as disp
import screens
import test_app
from test_app import loaded  # noqa: F401


@pytest.fixture(params=("landscape", "upright"))
def device(request, loaded):  # noqa: F811
    d = test_app.D()
    if request.param == "upright":
        screens.turn(d, True)
    yield loaded + (d,)
    screens.turn(d, False)


def draw(d, name, cfg, full=False):
    for _ in range(2):                                  # the second time without the highlight of the key
        screens.draw_screen(d, name, cfg, full)
        full = False


def same(d, name, cfg, what):
    """The page as it is now = the page drawn completely"""
    draw(d, name, cfg)
    now = bytes(M5.Lcd.pix)
    d.clear()
    draw(d, name, cfg, True)
    if now != bytes(M5.Lcd.pix):
        bad = [i // 3 for i in range(0, len(now), 3) if now[i:i + 3] != M5.Lcd.pix[i:i + 3]]
        xs, ys = [i % d.WIDTH for i in bad], [i // d.WIDTH for i in bad]
        pytest.fail("{}: {} pixels, x {}-{}, y {}-{}".format(what, len(bad), min(xs), max(xs), min(ys), max(ys)))


def press(name, cfg, key):
    x, y, w, h = next(b for k, _l, b in A.KB.keys(A.KB_Y) if k == key)
    return screens.touch(name, x + w // 2, y + h // 2, cfg)


def write(d, name, cfg, keys):
    for k in keys:
        assert press(name, cfg, k) is True
        same(d, name, cfg, "key " + k)


KEYS = ("h", "a", " ", "ö", "SIGNS", "1", "SIGNS", "SHIFT", "l", "DEL", "DEL", "WORD", "DEL", "DEL", "DEL")


def test_conversation(device):
    cfg, m, d = device
    ids = {m.chat_name(c): c for c in m.chat_list()}
    for name in ("Public", "Alice"):
        c = ids[name]
        A.on_nav("chats")
        A.open_chat(c)
        d.clear()
        draw(d, "chats", cfg, True)
        for _ in range(2):
            assert screens.touch("chats", 200, A._input_y() + 20, cfg) is True and A.S["typing"]
            same(d, "chats", cfg, "keyboard on")
            write(d, "chats", cfg, KEYS)
            A.DRAFTS[c] = "Ein langer Text mit Umlauten: äöü " * 6
            same(d, "chats", cfg, "long text")
            A.DRAFTS[c] = "kurz"
            assert press("chats", cfg, "CLOSE") is True and not A.S["typing"]
            same(d, "chats", cfg, "keyboard off")
        A.S["ask"] = 1
        same(d, "chats", cfg, "question")
        A.S["ask"] = None
        same(d, "chats", cfg, "question gone")
        A.DRAFTS.pop(c)
        same(d, "chats", cfg, "hint")


def test_conversation_scrolling(device):
    cfg, m, d = device
    c = next(c for c in m.chat_list() if m.chat_name(c) == "Public")
    A.open_chat(c, typing=True)
    d.clear()
    draw(d, "chats", cfg, True)
    for box in (A.OLDER, A.OLDER, A.NEWER, A.OLDER):
        test_app.tap("chats", cfg, box)
        same(d, "chats", cfg, "scrolling")
    A.S["typing"] = False
    same(d, "chats", cfg, "keyboard off")


def test_search_console_and_fields(device):
    cfg, m, d = device
    A.on_nav("contacts")
    for i in range(20):
        m.contacts["%064x" % i] = dict(next(iter(m.contacts.values())), key="%064x" % i, name="Nr %d" % i)
    d.clear()
    draw(d, "contacts", cfg, True)
    assert test_app.tap("contacts", cfg, A.C_SEARCH) is True and A.S["searching"]
    same(d, "contacts", cfg, "search on")
    write(d, "contacts", cfg, ("n", "r", "DEL"))
    assert press("contacts", cfg, "CLOSE") is True
    same(d, "contacts", cfg, "search off")
    rep = A.S["contact"] = next(k for k, c in m.contacts.items() if c["name"] == "RP-Turm")
    A._manage()
    d.clear()
    draw(d, "contacts", cfg, True)
    write(d, "contacts", cfg, KEYS)
    s = m.repeaters.session(rep)
    s.update(role="admin", at=1700000000, status=None)
    s["log"] = [(0, "<", "line %d" % i) for i in range(40)]
    A.S["rep"].update(tab="console", typing=False, text="")
    same(d, "contacts", cfg, "console")
    y = A.NAV_Y - 30
    assert screens.touch("contacts", 300, y, cfg) is True and A.S["rep"]["typing"]
    same(d, "contacts", cfg, "console, keyboard on")
    write(d, "contacts", cfg, KEYS)
    assert press("contacts", cfg, "CLOSE") is True
    same(d, "contacts", cfg, "console, keyboard off")
    s.update(role="", at=0)
    A.on_nav("chats")
    A.start_new()
    d.clear()
    draw(d, "chats", cfg, True)
    write(d, "chats", cfg, KEYS)


def test_values_on_tiles(device):
    """Values change, rows and buttons come and go: no remains on the tiles."""
    cfg, m, d = device
    A.on_nav("node")
    d.clear()
    draw(d, "node", cfg, True)
    m.trend = [[-108, 1.0], None, [-104, 3.0], [-105, None], [-105, 2.5]]
    m.stats = {"noise": -108, "uptime": 6000, "sent": 5, "recv": 123456, "rx_errors": 7}
    m.info["name"] = "Jörg y"
    for text in ("Trace: a2 (SNR 5.5), 3f (SNR 7.5), b1 (SNR 1.5)", "Advert sent"):
        m.note(text)
        same(d, "node", cfg, "log")
    for state in ("connecting", "lost", "loading", "displaced", "online"):
        m.state = state
        same(d, "node", cfg, state)
    A._sure("reboot")
    same(d, "node", cfg, "question")
    A.S["sure"] = None
    A.on_nav("chats")
    d.clear()
    draw(d, "chats", cfg, True)
    left, right = A._chat_lists()
    gone = {}
    for step in range(3):
        if step == 1:                                   # more than one page, then back to less than before
            for i in range(9):
                m.store.add("d-%064x" % i, dict(m.store.chats[right[0]]["msgs"][-1], own=False))
        if step == 2:
            gone = [c for c in m.store.chats if c[:2] == "d-"]
            for c in gone:
                del m.store.chats[c]
        for sel in (0, 3, None):
            A.S["sel"] = sel
            same(d, "chats", cfg, "chats %d, row %s" % (step, sel))


def test_interrupted(device):
    """The keyboard comes and goes while the page is still being drawn."""
    cfg, m, d = device
    A.open_chat(next(c for c in m.chat_list() if m.chat_name(c) == "Public"))
    for stop in range(0, 90, 7):
        d.clear()
        draw(d, "chats", cfg, True)
        for n in (stop, 3, stop // 2):
            A.S["typing"] = not A.S["typing"]
            for i, _ in enumerate(screens.draw_gen(d, "chats", cfg, False)):
                if i >= n:
                    break
        same(d, "chats", cfg, "interrupted at %d" % stop)


def test_typing_does_not_flash(device, monkeypatch):
    """While typing, no large area gets the colour of the frame or goes dark: only the text and the cursor change."""
    cfg, m, d = device
    A.open_chat(next(c for c in m.chat_list() if m.chat_name(c) == "Public"), typing=True)
    draw(d, "chats", cfg, True)
    assert press("chats", cfg, "h") is True
    draw(d, "chats", cfg)                               # small letters, "Send" is active now
    calls = []
    fill = M5.Lcd._fill
    monkeypatch.setattr(M5.Lcd, "_fill", lambda x, y, w, h, c: (calls.append((x, y, w, h, c)), fill(x, y, w, h, c)))
    assert press("chats", cfg, "a") is True
    draw(d, "chats", cfg)
    y0 = A._input_y()
    field = [c for c in calls if y0 <= c[1] < y0 + A.BTN_H and c[0] < A.SIDE_X - 12]
    accent = disp.themed(disp.ACCENT)
    assert field and all(w * h <= 48 for _x, _y, w, h, c in field if c == accent)
    assert all(c[1] >= y0 for c in calls)               # the messages are not touched
    keys = [c for c in calls if c[1] >= A.KB_Y]
    assert keys and not any(c == disp.themed(disp.BLACK) and w * h > 200 for _x, _y, w, h, c in keys)
