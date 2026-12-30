"""Tab5 held upright (720x1280): the position from the sensor, all pages and touches in the other arrangement."""
import M5
import pytest

import app
import app_screens as A
import hal
import keyboard
import posture
import screens
import test_app
from fake_node import FakeNode
from test_app import cid, key, loaded, render, tap  # noqa: F401 (loaded is a fixture)
import mesh_proto as P


class D(test_app.D):
    def __init__(self):
        super().__init__()
        self.turn(True)


@pytest.fixture
def upright(loaded, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_app, "D", D)
    M5.Lcd.text_pos = []
    screens.arrange(True)
    yield loaded
    M5.Lcd.setRotation(hal.ROTATION_LANDSCAPE)
    screens.arrange(False)


def held(right=0.0, up=0.0, z=0.0):
    a = [z, z, z]
    a[hal.ACCEL_RIGHT[0]] = right * hal.ACCEL_RIGHT[1]
    a[hal.ACCEL_UP[0]] = up * hal.ACCEL_UP[1]
    return tuple(a)


def test_only_two_positions(monkeypatch):
    p = posture.position
    assert p(0.0, 1.0, 1.0) is False and p(1.0, 0.0, 1.0) is True
    assert p(0.0, 0.6, 1.0) is False and p(0.6, 0.1, 1.0) is True           # leaning back
    for neither in ((0, 0, 1.0), (0.7, 0.7, 1.0), (-1.0, 0, 1.0), (0, -1.0, 1.0), (0.0, 1.8, 1.8), (0, 0, 0)):
        assert p(*neither) is None
    monkeypatch.setattr(posture, "_S", {"seen": None, "n": 0, "errors": 0})
    monkeypatch.setattr(M5.Imu, "accel", held(right=1.0), raising=False)
    assert [posture.poll() for _ in range(4)] == [None, None, True, True]   # a push does not turn the picture
    M5.Imu.accel = held(up=1.0)
    assert [posture.poll() for _ in range(3)] == [None, None, False]
    M5.Imu.accel = (0.0, 0.0, 0.0)                                          # sensor without values
    assert posture.poll() is None and posture.at_boot(lambda ms: None) is False
    M5.Imu.accel = held(right=1.0)
    assert posture.at_boot(lambda ms: None) is True
    M5.Imu.accel = None                                                     # sensor missing: gives up
    for _ in range(8):
        assert posture.poll() is None
    assert posture._S["errors"] == 5


def inside(boxes, y0=A.TOP, y1=1124):
    for i, (x, y, w, h) in enumerate(boxes):
        assert x >= 0 and x + w <= 720 and y >= y0 and y + h <= y1, boxes[i]
        for a, b, c, d in boxes[:i]:
            assert x >= a + c or a >= x + w or y >= b + d or b >= y + h, (boxes[i], (a, b, c, d))


def test_navigation_in_two_rows(upright):
    tabs = [b for _n, b in screens._tabs()]
    inside(tabs, 1124, 1280)
    assert len({b[1] for b in tabs}) == 2 and [b[0] for b in tabs[:3]] == [b[0] for b in tabs[3:]]
    for nm, (x, y, w, h) in screens._tabs():
        assert screens.nav_hit(x + w // 2, y + h // 2) == nm


def test_places_do_not_overlap(upright):
    for k, (x, y, w, h) in enumerate(A.CH_BOX):
        inside([(x, y + 62, w, A.ROWS * A.ROW_H), (A.ADD, A.CH_ALL)[k]] + A.CH_PAGE[k], y, y + h)
    inside(A.CH_BOX)
    inside([A.BACK, A.QR_BTN, A.DEL_BTN, A.OLDER, A.NEWER, (0, A.AREA_Y, 720, 100)])
    inside([A.BACK, A.N_FIELD, A.N_CREATE, A.N_SCAN, *A.N_KINDS])
    inside([A.SCAN_BACK, (A.SCAN_X, A.SCAN_Y, 320, 240), A.SCAN_ADD, A.SCAN_AGAIN])
    inside(A._filters() + [A.C_SEARCH, (16, A.C_Y, A.LIST_W, A._c_rows() * A.C_ROW)] + A.SIDE + [A.C_ADD])
    inside(list(A.N_TILE.values()))
    inside(A.NODE_BOXES, A.N_TILE["actions"][1], sum(A.N_TILE["actions"][1::2]))
    inside([A.NODE_SET, A.NODE_CON], A.N_TILE["setup"][1], sum(A.N_TILE["setup"][1::2]))
    inside([A.HEAD, A.R_BOX, A.R_ACT])
    inside(A.R_BOXES, A.R_ACT[1], sum(A.R_ACT[1::2]))
    inside([A.HEAD, A.STATS, *A.CHARTS])
    inside([A.HEAD, *A.CT_BOX])
    inside([A.BACK, *A.CON_KINDS, A.CON_FIND, (16, A.CON_Y, 688, A.NEAR_ROWS * A.SET_ROW)])
    inside(A.ACTIONS)
    inside([A.BACK, *A.SET_TABS, (16, A.SET_Y, 688, 7 * A.SET_ROW)])
    for t in A.N.TABLE:
        if t[3] not in A.N.TYPED:
            inside([A.BACK, (16, A.BODY[1], 688, 88)] + [b for _v, _t, b in A._set_options(t[0])] + [(16, 1090, 688, 30)])
    inside(A.M_BTN + [(0, A.TOP, A.M_W, A.M_H)])
    inside([A.CC_NODE, A.CC_MSG, (16, screens.SPLIT["y0"], 688, screens.SPLIT["y1"] - screens.SPLIT["y0"])])
    kb = keyboard.Keyboard()
    for kb.layout in keyboard.LETTERS:
        for kb.signs in (False, True):
            keys = kb.keys(A.KB_Y)
            inside([b for _k, _l, b in keys], A.KB_Y)
            for k, _l, (x, y, w, h) in keys:
                assert kb.touch(x + w // 2, y + h // 2, A.KB_Y) == k and h >= 70 and w >= 44


def test_all_pages_fit(upright):
    cfg, m = upright
    for page in screens.active_screens():
        assert render(page, cfg)
    for key in [None] + [t[0] for t in A.N.table(m)]:
        for tab in range(4) if key is None else (0,):
            A.S["set"] = {"tab": tab, "key": key, "text": "", "busy": False, "note": None}
            assert render("node", cfg)
    A._open_connection()
    assert "Bluetooth" in render("node", cfg)
    A.S["con"]["pick"] = {"addr": "01:02:03:04:05:06", "type": 0, "name": "MeshCore-Test", "rssi": -60}
    assert "Connect" in render("node", cfg)
    A.on_nav("contacts")
    rep = next(k for k, c in m.contacts.items() if c["name"] == "RP-Turm")
    for state in ({"contact": rep}, {"contact": None, "share": "me"}):
        A.S.update(state)
        render("contacts", cfg)
    A.S.update(share=None, contact=rep)
    A._manage()
    assert any("not stored" in t for t in render("contacts", cfg))
    s = m.repeaters.session(rep)
    s.update(role="admin", at=1700000000, status=None)
    render("contacts", cfg)
    A.S["rep"].update(tab="console", typing=True)
    render("contacts", cfg)
    s.update(role="", at=0)
    A.on_nav("chats")
    A.start_new()
    render("chats", cfg)
    A.S["scan"] = {"what": "channel", "kind": 0, "state": "end", "name": "", "key": b"", "text": "The camera does not work"}
    assert "Scan again" in render("chats", cfg)
    A.S["scan"] = A.S["new"] = None
    # the widths of the fonts are only estimated here (wider than on the device): nothing may start outside
    assert all(0 <= x < 720 for _s, x, _w in M5.Lcd.text_pos)


def test_writing_and_paging(upright):
    cfg, m = upright
    c = cid(m, "Familie")
    for i in range(60):
        m._received(P.message(FakeNode.channel(7, "Mama: Zeile %d " % i + "wort " * (i % 40))))
    A.open_chat(c)
    seen = " ".join(render("chats", cfg))
    assert "Zeile 59" in seen
    for _ in range(80):
        tap("chats", cfg, A.OLDER)
        seen += " ".join(render("chats", cfg, False))
    assert all("Zeile %d " % i in seen + " " for i in range(60)) and A.S["scroll"] > 0
    for _ in range(80):
        tap("chats", cfg, A.NEWER)
        render("chats", cfg, False)
    assert A.S["scroll"] == 0
    assert screens.touch("chats", 200, A._input_y() + 20, cfg) and A.S["typing"]
    render("chats", cfg)
    for k in ("h", "ö", "SIGNS", "1"):
        assert key(cfg, k) is True
    assert A.DRAFTS[c] == "Hö1"
    # turned while writing: text and keyboard stay
    d = test_app.D()
    screens.turn(d, False)
    M5.Lcd.texts = []
    screens.draw_screen(d, "chats", cfg)
    assert A.S["typing"] and A.S["chat"] == c and "Ho1" in M5.Lcd.texts and key(cfg, "2") is True and A.DRAFTS[c] == "Hö12"
    screens.turn(d, True)
    assert key(cfg, "DONE") is True and len(app.JOBS) == 1


def test_lists_and_search(upright):
    cfg, m = upright
    assert A.ROWS == 5
    render("chats", cfg)
    assert screens.touch("chats", 600, A.CH_BOX[0][1] + 82, cfg) == "full" and A.S["chat"]       # the whole width belongs to the row
    A.on_nav("chats")
    assert tap("chats", cfg, A.ADD) == "full" and A.S["new"]
    A.on_nav("chats")
    assert tap("chats", cfg, A.CH_ALL) is True and m.unread() == (0, 0)
    A.on_nav("contacts")
    render("contacts", cfg)
    for i in range(20):
        m.contacts["%064x" % i] = dict(next(iter(m.contacts.values())), key="%064x" % i, name="Nr %d" % i)
    assert tap("contacts", cfg, A.SIDE[1]) is True and A.S["c_page"] == 1
    assert tap("contacts", cfg, A.C_SEARCH) is True and A.S["searching"]
    render("contacts", cfg)
    assert key(cfg, "n", "contacts") is True and key(cfg, "r", "contacts") is True and len(A._found()) == 20
    render("contacts", cfg)
    side = A._c_side()
    assert side[0][1] + side[0][3] <= A.KB_Y and side[0][1] >= A.C_Y + A._c_rows() * A.C_ROW
    assert tap("contacts", cfg, side[1]) is True and A.S["c_page"] == 1
    assert screens.touch("contacts", 300, A.C_Y + A.C_ROW + 10, cfg) == "full" and A.S["contact"]


def test_clock_and_map(upright):
    cfg, m = upright
    render("clock", cfg)
    assert screens.touch("clock", 300, 300, cfg) is False
    assert tap("clock", cfg, A.CC_NODE) == ("goto", "node")
    assert screens.touch("clock", 300, A.CC_ROW_Y + 20, cfg) == ("goto", "chats") and A.S["chat"]
    A.on_nav("clock")
    A.S["keep"] = False
    A.on_nav("map")
    A.VIEW.update(z=8, sel=None)
    assert any("BKG" in t for t in render("map", cfg))                      # the licence of the map
    assert tap("map", cfg, A.M_BTN[0]) is True and A.VIEW["z"] == 9
    assert screens.touch("map", 100, A.TOP + 880, cfg) is True
    A.VIEW.update(z=None, x=0, y=0, sel=None)
    A.on_nav("chats")
