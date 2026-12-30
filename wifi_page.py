"""
WiFi on the display: page System, button "WiFi". Search for networks, choose one, enter its password, connect at once.

wifi_manager.scan() and join() do the work; settings are only saved when the connection stands. Drawing helpers, keyboard and places
come from app_screens. The page counts as part of "system", so the display lock protects it as well.
"""

import app
import app_screens as A
import display as disp
import gfx
import live_state
import wifi_manager
from mesh_text import draw as put, draw_right, fit, shown

MAX_PASSWORD = 64                       # 63 characters, or 64 digits of a ready key
# nets: [(name, dBm, open?)], pick: chosen network, note: (text, ok)
S = {"on": False, "nets": None, "page": 0, "pick": None, "text": "", "show": False, "busy": "", "note": None}


def is_open():
    return S["on"]


def show():
    S.update(on=True, nets=None, page=0, pick=None, text="", show=False, note=None)
    if not S["busy"]:
        _search()
    return "full"


def close():
    S.update(on=False, pick=None, text="", note=None)


def rows():
    return A.NEAR_ROWS


def _search():
    S.update(busy="scan", note=None)

    async def job():
        try:
            S["nets"] = await wifi_manager.scan()
            S["note"] = None if S["nets"] else ("No networks found", False)
        except OSError as e:
            S["note"] = ("Search failed: {}".format(e), False)
        S.update(busy="", page=0)
        A._refresh()
    app.JOBS.append(job())


def _known(name):
    w = app.CFG.get("wifi") or {}
    return w.get("ssid") == name and bool(w.get("password"))


def _connect():
    name, _dbm, free = S["pick"]
    text = S["text"]
    if S["busy"]:
        return True
    if not text and _known(name):
        text = app.CFG["wifi"]["password"]
    if not free and len(text.encode()) < 8:
        S["note"] = ("The password has at least 8 characters", False)
        return True
    S.update(busy="join", note=None)

    async def job():
        ok, msg = await wifi_manager.join(app.CFG, name, "" if free else text, app._save_now)
        S.update(busy="", note=(shown(msg), ok))
        if ok:
            S.update(pick=None, text="")            # back to the list, the password is not kept here
        A._refresh()
    app.JOBS.append(job())
    return True


def _state():
    """-> (text, ok?) about the connection as it is"""
    net = live_state.STATE.get("net") or {}
    if net.get("mode") == "sta":
        return ("Connected to {}, {}".format(shown(net.get("ssid") or "?"), net.get("ip")), True) if net.get("sta_ok") else \
            ("{} is not in reach, trying again".format(shown(net.get("ssid") or "?")), False)
    if net.get("mode") == "ap":
        return "Not connected, own WiFi: {}".format(shown(net.get("ssid") or "?")), None
    return "WiFi is off", None


def _note(d, x, y, w):
    text, ok = {"scan": ("Searching ...", None), "join": ("Connecting, this can take 20 seconds ...", None)}.get(S["busy"]) or S["note"] or _state()
    A._line(d, "w_note", x, y, w, text, disp.UP if ok else disp.FG_DIM if ok is None else disp.AMBER, bg=gfx.CARD)


def draw(d, full):
    """Generator"""
    view = S["pick"] and S["pick"][0]
    if full:
        A.DRAWN.clear()
    elif A.DRAWN.get("w_view", view) != view:       # opened or closed by an action
        A.DRAWN.clear()
        h = (A.NAV_Y - A.TOP) // 4
        for i in range(4):
            d.clear_rect(0, A.TOP + i * h, A.W, h)
            yield
    A.DRAWN["w_view"] = view
    yield from A._card(d, "head", A.HEAD)
    A._button(d, "back", A.BACK, "Back", bg=gfx.CARD)
    if S["pick"]:
        yield from _password(d)
        return
    yield
    _note(d, 152, A.TOP + 23, A.W - 190)
    yield
    n, last = rows(), max(0, (len(S["nets"] or ()) - 1) // rows())
    S["page"] = max(0, min(S["page"], last))
    A._button(d, "w_up", A.CON_KINDS[0], "Up", off=S["page"] == 0)
    A._button(d, "w_down", A.CON_KINDS[1], "Down", off=S["page"] >= last)
    yield
    A._button(d, "w_find", A.CON_FIND, "Search networks", off=bool(S["busy"]))
    yield from A._rows_card(d, "w", A.CON_Y, n)
    yield
    net = live_state.STATE.get("net") or {}
    here = net.get("ssid") if net.get("mode") == "sta" and net.get("sta_ok") else None
    nets = (S["nets"] or [])[S["page"] * n:][:n]
    for i in range(n):
        p = nets[i] if i < len(nets) else None
        sig = p and (p[0], p[1], p[2], p[0] == here, _known(p[0]))
        if not A._new(("w_row", i), sig):
            continue
        y = A.CON_Y + i * A.SET_ROW
        A._row_bg(d, y, p and i)
        if p:
            word = "connected" if sig[3] else "saved" if sig[4] else "open" if p[2] else ""
            put(d, fit(d, shown(p[0]), "small", A.W - 360), 40, y + 19, disp.UP if sig[3] else disp.FG, "small", gfx.CARD)
            draw_right(d, word + ("   " if word else "") + "{} dBm".format(p[1]), A.W - 40, y + 19, disp.FG_DIM, "small", gfx.CARD)
        yield


def _password(d):
    name, _dbm, free = S["pick"]
    A._line(d, "title", 152, A.TOP + 23, A.W - 190, shown(name), disp.ACCENT, bg=gfx.CARD)
    yield from A._card(d, "form", A.FORM)
    yield
    text = S["text"]
    A._field(d, "w_f", A.N_FIELD, text if S["show"] else "*" * (len(text) - 1) + text[-1:], "Open network, no password" if free else "Password", on=gfx.CARD)
    yield
    A._button(d, "w_ok", A.N_CREATE, "Connect", active=not S["busy"], off=bool(S["busy"]), bg=gfx.CARD)
    A._button(d, "w_show", A.N_KINDS[0], "Hide password" if S["show"] else "Show password", off=free, bg=gfx.CARD)
    yield
    hint = "Anybody can read along in an open network." if free else "Empty: the saved password." if _known(name) else "It is saved on the Tab5 when the connection stands."
    y = A.N_KINDS[0][1] + (70 if A.PORTRAIT else 62)
    yield from A._para(d, "w_h", 36, y, hint, disp.FG_DIM, gfx.CARD)
    y += 84 if A.PORTRAIT else 40
    if S["busy"] or S["note"]:
        _note(d, 36, y, A.W - 72)
    else:
        A._line(d, "w_note", 36, y, A.W - 72, "", bg=gfx.CARD)
    yield
    yield from A._keyboard(d)


def _back():
    if S["busy"] == "join":
        return False
    if S["pick"]:
        S.update(pick=None, text="", note=None)
    else:
        close()
    return "full"


def _write(text):
    if not S["pick"][2] and not S["busy"]:
        S.update(text=text[:MAX_PASSWORD], note=None)


def touch(x, y):
    if gfx.hit(A.BACK, x, y, 6):
        return _back()
    if S["pick"]:
        if y >= A.KB_Y:
            k = A.KB.touch(x, y, A.KB_Y)
            if k == "CLOSE":
                return _back()
            if k == "DONE":
                return _connect()
            if k:
                _write(A.KB.apply(k, S["text"]))
            return True
        if gfx.hit(A.N_CREATE, x, y, 6):
            return _connect()
        if gfx.hit(A.N_KINDS[0], x, y, 4):
            S["show"] = not S["show"]
            return True
        return False
    if S["busy"]:
        return False
    for i, step in ((0, -1), (1, 1)):
        if gfx.hit(A.CON_KINDS[i], x, y, 4):
            S["page"] += step
            return True
    if gfx.hit(A.CON_FIND, x, y, 4):
        _search()
        return True
    i = (y - A.CON_Y) // A.SET_ROW
    nets = S["nets"] or []
    if y < A.CON_Y or i >= rows() or S["page"] * rows() + i >= len(nets):
        return False
    S.update(pick=nets[S["page"] * rows() + i], text="", show=False, note=None)
    A.KB.reset("Connect", shift=False, password=True)
    return "full"


def key(k):
    """Key of a USB keyboard"""
    if k == "ESC":
        return _back()
    if not S["pick"]:
        return False
    if k == "ENTER":
        return _connect()
    text = A._edit(k, S["text"])
    if text is None:
        return False
    _write(text)
    A.KB.shift = False
    return True
