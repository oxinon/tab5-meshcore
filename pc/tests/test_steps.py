"""No step of drawing may hold up the loop: the duration on the device is estimated from what is drawn.
The costs were measured on a Tab5 (landscape): areas 40 ns per pixel, texts by size and length."""
import M5
import pytest

import app
import app_screens as A
import screens
import test_app
from test_app import loaded  # noqa: F401

LIMIT = 22.0                                        # ms, estimated; the longest hint in one line takes 20
LINE = 35.0                                         # a full line of text with many umlauts is drawn in one go, otherwise it would flash


class Meter:
    """Adds up what the drawing commands of one step would take on the device."""
    def __init__(self, monkeypatch):
        self.ms, self.calls = 0.0, []
        lcd = type(M5.Lcd)
        self.nested = False

        def wrap(name, cost):
            old = getattr(lcd, name)

            def f(me, *a, **k):
                if self.nested:                     # drawn by another command, already counted
                    return old(me, *a, **k)
                c = cost(me, *a)
                self.ms += c
                self.calls.append("{} {} {:.1f}".format(name, [x for x in a if isinstance(x, (int, str))][:5], c))
                self.nested = True
                try:
                    return old(me, *a, **k)
                finally:
                    self.nested = False
            monkeypatch.setattr(lcd, name, f)

        def text(me, s, _x, _y, font=None):
            px = getattr(font, "px", 24)
            return 0.6 + len(str(s)) * (0.12 if px < 24 else 0.19 if px < 40 else 0.45 if px < 56 else 0.6)

        wrap("fillRect", lambda me, x, y, w, h, c: 0.15 + w * h * 40e-6)
        wrap("fillRoundRect", lambda me, x, y, w, h, r, c: 0.25 + w * h * 40e-6 + w * 0.003)
        wrap("drawRoundRect", lambda me, x, y, w, h, r, c: 0.1 + w * 0.001)
        wrap("drawLine", lambda me, x0, y0, x1, y1, c: 0.05 + (abs(x1 - x0) + abs(y1 - y0)) * 0.0008)
        wrap("textWidth", lambda me, s, *a: 0.05 + len(str(s)) * 0.01)
        for n in ("drawString", "drawCenterString", "drawRightString"):
            wrap(n, text)

    def take(self):
        r = self.ms, self.calls
        self.ms, self.calls = 0.0, []
        return r


@pytest.fixture(params=("landscape", "upright"))
def device(request, loaded):  # noqa: F811
    d = test_app.D()
    if request.param == "upright":
        screens.turn(d, True)
    yield loaded + (d,)
    screens.turn(d, False)


def test_steps_are_short(device, monkeypatch):
    cfg, m, d = device
    meter = Meter(monkeypatch)
    slow = []

    def run(what, page, full=True):
        meter.take()
        gen = screens.draw_gen(d, page, cfg, full)
        i = 0
        while True:
            end = next(gen, 1)
            ms, calls = meter.take()
            if ms > (LINE if what == "long text" else LIMIT):
                slow.append("{} step {}: {:.0f} ms\n      {}".format(what, i, ms, "\n      ".join(calls)))
            if end == 1:
                break
            i += 1

    names = {c["name"]: k for k, c in m.contacts.items()}
    ids = {m.chat_name(c): c for c in m.chat_list()}
    for name in ("Public", "Alice"):
        A.on_nav("chats")
        run("chats", "chats")
        A.open_chat(ids[name])
        run("conversation " + name, "chats")
        A.S["typing"] = True
        run("keyboard", "chats", False)
        A.DRAFTS[ids[name]] = "H"
        run("first letter", "chats", False)
        A.DRAFTS[ids[name]] = "Ein langer Text mit Umlauten: \xe4\xf6\xfc " * 6
        run("long text", "chats", False)
        A.DRAFTS.pop(ids[name])
        A.S["typing"] = False
        run("keyboard off", "chats", False)
        A.S["ask"] = 1
        run("question", "chats", False)
        A.S["ask"] = None
    A.on_nav("chats")
    A.start_new()
    run("new channel", "chats")
    A.S["new"] = None
    A.S["scan"] = {"what": "channel", "kind": 0, "state": "run", "name": "", "key": b"", "text": ""}
    run("scan", "chats")
    A.S["scan"].update(state="found", name="Test", key=bytes(range(16)))
    run("scan found", "chats", False)
    A.S["scan"] = None
    A.S["share"] = ids["Public"]
    run("QR code", "chats")
    A.on_nav("contacts")
    run("contacts", "contacts")
    A.S["searching"] = True
    run("search", "contacts", False)
    A.S.update(searching=False, share="me")
    run("own contact", "contacts")
    A.S["share"] = None
    for n in ("Alice", "RP-Turm"):
        A.S["contact"] = names[n]
        run("contact " + n, "contacts")
    A._manage()
    run("log in", "contacts")
    m.repeaters.session(names["RP-Turm"])["role"] = "admin"
    for tab in ("status", "console"):
        A.S["rep"].update(tab=tab, typing=False)
        run("repeater " + tab, "contacts")
    A.S["rep"], A.S["tele"] = None, True
    run("values", "contacts")
    A.on_nav("node")
    m.trend = [[-108 + i % 5, i % 7] for i in range(300)]
    run("node", "node")
    m.trend = m.trend[1:] + [[-90, 3]]
    run("node, new values", "node", False)
    for tab in ("stats", "near"):
        A.S["rad"] = {"tab": tab}
        run("radio " + tab, "node")
    A.S["rad"] = None
    A._open_connection()
    run("connection", "node")
    A.S["con"] = None
    A._open_settings()
    app.JOBS.clear()
    A.S["set"]["busy"] = False
    for i in range(4):
        A.S["set"]["tab"] = i
        run("settings %d" % i, "node")
    for k in ("name", "preset", "clock"):
        A.S["set"].update(key=k, text="Test")
        run("setting " + k, "node")
    A.S["set"] = None
    A.on_nav("map")
    run("map", "map")
    A.on_nav("system")
    run("system", "system")
    run("system, new values", "system", False)
    assert not slow, "\n".join(slow)
