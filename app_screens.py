"""
Display pages of Tab5 MeshCore: "chats" (list and open conversation with keyboard), "contacts", "node".

draw(d, name, cfg, full) is a generator (yield after a few drawing calls). DRAWN remembers what is on the screen; with
full=False only what differs is drawn. So a refresh can be interrupted at any time (RESUMABLE).
arrange(portrait) sets all places on the screen, for landscape or upright.
touch(name, x, y, cfg) -> True (refresh), "full" (draw the page again), ("goto", page), False.
Texts on the device are English; the fonts are ASCII, umlauts are drawn by mesh_text.
"""

import M5

import app
import display as disp
import display_lock
import gfx
import hal
import keyboard
import mesh
import mesh_proto as P
import mesh_store
import node_settings as N
import ntp_clock
import qr
import repeater
import scanner
import screens
import tiles
import usb_keyboard
from gfx import CARD
from mesh_link import LinkError
from mesh_text import draw as put, draw_right, fit, shown, tail, width, wrap

ORDER = ["chats", "contacts", "map", "node"]
TITLES = {"chats": "Chats", "contacts": "Contacts", "map": "Map", "node": "Node"}
NO_CYCLE = ("map",)                         # the map server sees the area: only when somebody opens the page
RESUMABLE = ("chats", "contacts", "map", "node")

TOP = 64                                    # as in screens (which imports this module, so it has no values yet)
BTN_H = 58
OWN = 0x24384A                              # background of own messages
READ_MS = 120000                            # an open conversation only counts as read if somebody is there
CONFIRM_MS = 5000

DRAWN = {}
KB = keyboard.Keyboard()
S = {"scan": None,                          # reading a QR code: {"what": channel | contact, "state": run | found | busy | end,
                                            #   "kind", "name", "key", "text"}
     "chat": None, "typing": False, "scroll": 0, "page": 0, "ask": None, "touched": None, "keep": False, "total": 0,
     "contact": None, "c_page": 0, "c_type": 0, "query": "", "searching": False, "sure": None, "toast": None,
     "sel": None, "c_sel": None,            # row chosen with the arrow keys of a USB keyboard
     "rep": None,                           # managing the open contact, a repeater: {"tab": status | console, "text", "typing"}
     "set": None,                           # settings of the node: {"tab", "key": open setting or None, "text", "busy", "note"}
     "tele": False,                         # measured values of the open contact
     "rad": None,                           # radio of the node: {"tab": stats | near}
     "con": None,                           # connection to the node: {"nodes", "pick": chosen node or None, "text", "busy", "note"}
     "new": None, "share": None}            # new channel: {"name", "private", "busy"}; chat id of the QR code, "me" = own contact
DRAFTS = {}
SET_ROW = 70                                # height of a row in the lists of settings, connections and nodes in reach
HITS = []                                   # (y, height, message) of the open conversation
_LAYOUT = {}                                # message id -> lines, for the open conversation


def arrange(portrait):
    """All places on the screen. Called by screens.arrange(); the page has to be drawn completely afterwards.
    Landscape: buttons in a column on the right. Upright: lists over the whole width, buttons in a row below them."""
    global PORTRAIT, W, NAV_Y, KB_Y, SIDE_X, SIDE_W, LIST_W, LIST_END, SIDE, ADD, ROWS, CC_NODE, CC_MSG, CC_ROW_Y
    global TITLE_W, QR_BTN, DEL_BTN, OLDER, NEWER, AREA_Y, AREA_W, MSG_R, TEXT_W, ASK_W, N_FIELD, N_KINDS, N_SCAN, N_CREATE, N_TEXT
    global SCAN_X, SCAN_Y, SCAN_TX, SCAN_TY, SCAN_BACK, SCAN_ADD, SCAN_AGAIN, QR_X, QR_Y, SHARE_X, SHARE_BACK, SHARE_Y, SHARE_KEY
    global FILTER_BOXES, C_SEARCH, C_Y, C_ROW, C_ADD, C_ME, CT_X, CT_W, CT_TOAST, ACTIONS, NODE_BOXES, NODE_SET, NODE_CON, NODE_RAD, NEAR_ROWS, CHARTS, CON_KINDS, CON_FIND, CON_Y, SET_TABS, SET_Y, SET_COLS, R_TABS, R_TITLE, M_W, M_H, M_BTN
    keyboard.arrange(portrait)
    PORTRAIT = bool(portrait)
    W, NAV_Y = (720, 1124) if portrait else (1280, 636)
    KB_Y = NAV_Y - keyboard.HEIGHT              # 388, upright 812
    SIDE_X, SIDE_W = W - 152, 136               # column with buttons on the right
    LIST_W = W - 32 if portrait else SIDE_X - 32
    LIST_END = W if portrait else SIDE_X - 10   # touches right of it do not belong to the list
    three = [(16 + i * 232, 224) for i in range(3)]             # upright: three boxes side by side
    # clock page: node and latest messages
    x, y, w = (16, TOP + 504, 688) if portrait else (648, TOP + 16, 608)
    CC_NODE, CC_MSG = (x, y, w, 204), (x, y + (216 if portrait else 220), w, 320)
    CC_ROW_Y = CC_MSG[1] + 54
    # lists: up, down, all read; "+ Channel"
    if portrait:
        y = NAV_Y - 74
        SIDE = _row(y) + [(560, y, 144, 66)]
        ADD = (400, y, 152, 66)
        ROWS = (y - 6 - TOP - 6) // ROW_H       # 12
    else:
        SIDE = [(SIDE_X, TOP + 8, SIDE_W, 96), (SIDE_X, TOP + 116, SIDE_W, 96), (SIDE_X, NAV_Y - 74, SIDE_W, 66)]
        ADD = (SIDE_X, NAV_Y - 152, SIDE_W, 66)
        ROWS = 7
    C_ADD, C_ME = ADD, SIDE[2]
    # conversation; upright its buttons are in a second row
    if portrait:
        QR_BTN, DEL_BTN, OLDER, NEWER = [(16 + i * 174, TOP + 66, 166, 54) for i in range(4)]
        TITLE_W, AREA_Y, AREA_W, MSG_R, TEXT_W, ASK_W = 544, TOP + 126, W, W - 16, 580, 346
    else:
        QR_BTN, DEL_BTN = (SIDE_X - 148, TOP + 6, 136, 54), (SIDE_X - 296, TOP + 6, 136, 54)
        OLDER, NEWER = (SIDE_X, TOP + 6, SIDE_W, 54), (SIDE_X, TOP + 66, SIDE_W, 54)
        TITLE_W, AREA_Y, AREA_W, MSG_R, TEXT_W, ASK_W = 938, TOP + 66, SIDE_X - 8, SIDE_X - 24, 840, 640
    # new channel, login at a repeater
    N_FIELD, N_CREATE = (16, TOP + 72, SIDE_X - 28, BTN_H), (SIDE_X, TOP + 72, SIDE_W, BTN_H)
    w = 340 if portrait else 360
    N_KINDS = ((16, TOP + 142, w, 54), (W - 356 if portrait else 392, TOP + 142, w, 54))
    N_SCAN, N_TEXT = ((16, TOP + 206, 688, 54), TOP + 280) if portrait else ((768, TOP + 142, 348, 54), TOP + 212)
    # reading a QR code: place of the picture, of the texts and buttons
    SCAN_X, SCAN_Y = ((W - scanner.W) // 2, TOP + 84) if portrait else (32, TOP + 46)
    SCAN_TX, SCAN_TY = (24, SCAN_Y + scanner.H + 32) if portrait else (SCAN_X + scanner.W + 40, TOP + 132)
    SCAN_BACK = BACK if portrait else (SCAN_TX, TOP + 46, 120, 54)
    SCAN_ADD, SCAN_AGAIN = (SCAN_TX, SCAN_TY + 248, 240, 66), (SCAN_TX + 256, SCAN_TY + 248, 240, 66)
    # showing a QR code
    QR_X, QR_Y = ((W - QR_SIZE) // 2, TOP + 72) if portrait else (32, TOP + 8)
    SHARE_X = 40 if portrait else QR_X + QR_SIZE + 40
    SHARE_BACK = BACK if portrait else (SHARE_X, TOP + 14, 120, 54)
    SHARE_Y, SHARE_KEY = (QR_Y + QR_SIZE + 22, 8 + 8) if portrait else (TOP + 100, 8)       # texts; bytes of the key per line
    # contacts
    if portrait:
        FILTER_BOXES = [(16 + i % 4 * 174, TOP + 8 + i // 4 * 62, 166, 54) for i in range(6)]
        C_SEARCH = (364, TOP + 70, 340, 54)
        C_Y, C_ROW, CT_X, CT_W, CT_TOAST = TOP + 134, 88, 220, 484, TOP + 420
        ACTIONS = [(three[i % 3][0], TOP + 480 + i // 3 * 84, 224, 72) for i in range(9)]
        NODE_BOXES = [(three[i % 3][0], NAV_Y - 170 + i // 3 * 84, 224, 72) for i in range(6)]
    else:
        FILTER_BOXES = [(16 + i * 152, TOP + 8, 144, 54) for i in range(6)]
        C_SEARCH = (928, TOP + 8, 184, 54)
        C_Y, C_ROW, CT_X, CT_W, CT_TOAST = TOP + 72, 72, 300, 940, 424
        ACTIONS = [(16 + i % 4 * 314, 468 + i // 4 * 84, 306, 72) for i in range(8)]
        NODE_BOXES = [(16 + i * 209, 540, 200, 72) for i in range(6)]
    # settings of the node: its button on the page, tabs, first row or option, options side by side
    if portrait:
        NODE_RAD, NODE_CON, NODE_SET = [(x, NAV_Y - 254, w, 72) for x, w in three]
        CHARTS = [(16, TOP + 520 + i * 262, 688, 250) for i in range(2)]
        CON_KINDS, CON_FIND, CON_Y = [(x, TOP + 70, w, 58) for x, w in three], (16, TOP + 136, 688, 58), TOP + 206
        SET_TABS = [(16 + i * 174, TOP + 70, 166, 54) for i in range(4)]
        SET_Y, SET_COLS = TOP + 140, 2
    else:
        NODE_RAD, NODE_CON, NODE_SET = (540, 456, 236, 72), (784, 456, 236, 72), (1028, 456, 236, 72)
        CHARTS = [(16 + i * 628, 384, 620, 244) for i in range(2)]
        CON_KINDS, CON_FIND, CON_Y = [(x, TOP + 72, w, 58) for x, w in three], (W - 356, TOP + 72, 340, 58), TOP + 142
        SET_TABS = [(656 + i * 153, TOP + 6, 145, 54) for i in range(4)]
        SET_Y, SET_COLS = TOP + 72, 4
    NEAR_ROWS = (NAV_Y - CON_Y) // SET_ROW
    # managing a repeater
    R_TABS = (("status", "Status", (SIDE_X - 148, TOP + 6, 136, 54)), ("console", "Console", (SIDE_X, TOP + 6, SIDE_W, 54)))
    R_TITLE = 250 if portrait else 640
    # The map starts at (0, TOP); below it one line of text, upright two
    M_W, M_H = (W, NAV_Y - TOP - 150) if portrait else (SIDE_X - 12, NAV_Y - TOP - 44)
    M_BTN = [(16 + i * 139, NAV_Y - 74, 132, 66) if portrait else (SIDE_X, TOP + 8 + i * 112, SIDE_W, 96) for i in range(5)]
    # nothing of the old picture counts any more
    DRAWN.clear()
    _LAYOUT.clear()
    del HITS[:]


def _row(y):
    """Upright: buttons Up and Down of a list in a row at y"""
    return [(16, y, 104, 66), (128, y, 104, 66)]


def _refresh(ms=0):
    screens.REFRESH_AT[0] = hal.ticks_add(hal.ticks_ms(), ms)


app.ON_CHANGE.append(_refresh)
tiles.ON_TILE.append(_refresh)


def shows_seconds(name):
    return False


def on_nav(name):
    """A page was chosen in the navigation: start with its list."""
    if name != "map":
        tiles.want(())                      # stop loading
    if S["keep"]:                           # coming from a contact: show the conversation
        S["keep"] = False
        return
    _close_chat()
    S.update(page=0, contact=None, searching=False, sure=None, sel=None, c_sel=None, new=None, scan=None, rep=None, set=None, con=None, tele=False, rad=None)
    if name != "contacts":
        S.update(c_page=0, query="")


def _close_chat():
    S.update(chat=None, typing=False, scroll=0, ask=None, share=None)
    _LAYOUT.clear()


def open_chat(chat_id, typing=False):
    _close_chat()
    S.update(chat=chat_id, typing=typing, touched=hal.ticks_ms())
    KB.reset(shift=not DRAFTS.get(chat_id))
    app.M.read(chat_id)


def _run(coro, page=True):
    """Starts an action; its result is shown for a few seconds."""
    async def job():
        ok, text = await coro
        if page:
            S["toast"] = (shown(text), ok, hal.ticks_add(hal.ticks_ms(), 6000))
        _refresh()
    app.JOBS.append(job())


def _toast():
    t = S["toast"]
    if t and hal.ticks_diff(t[2], hal.ticks_ms()) <= 0:
        t = S["toast"] = None
    return t


# ---------------------------------------------------------------------
# Drawing helpers: draw only what has changed
# ---------------------------------------------------------------------
def _new(key, sig):
    """Has this part of the page to be drawn? Remembers it as drawn."""
    if DRAWN.get(key) == sig:
        return False
    DRAWN[key] = sig
    return True


def _button(d, key, box, label, active=False, color=None, off=False):
    old = DRAWN.get(key)
    if not _new(key, (box, label, active, color, off)):
        return
    x, y, w, h = box
    fill = (color or disp.ACCENT) if active else disp.BUTTON
    if not old or old[0] != box:                    # at the same place the button simply covers the old one, without a dark moment
        d.rect(x, y, w + 1, h + 1, disp.BLACK, fill=True)
    d.round_rect(x, y, x + w, y + h, 12, fill)
    col = gfx.ink(fill) if active else disp.FG_FAINT if off else color or disp.FG
    put(d, label, x + (w - width(d, label)) // 2, y + h // 2 - 14, col, bg=fill)


def _star(d, x, y, color=None):
    """Star of a favourite, 22 px; x, y = middle"""
    c = color or disp.ACCENT
    d.triangle(x, y - 11, x - 4, y + 2, x + 4, y + 2, c)
    d.triangle(x - 11, y - 3, x + 11, y - 3, x, y + 5, c)
    d.triangle(x - 7, y + 10, x - 3, y - 3, x + 5, y + 2, c)
    d.triangle(x + 7, y + 10, x + 3, y - 3, x - 5, y + 2, c)


def _line(d, key, x, y, w, text, color=disp.FG, size="small", bg=disp.BLACK, right=""):
    """One line of text, overwrites what was there."""
    if not _new(key, (x, y, w, text, color, size, right)):
        return
    d.rect(x, y, w, d.line_height(size), bg, fill=True)
    rw = 0
    if right:
        rw = width(d, right, size) + 16
        draw_right(d, right, x + w, y, disp.FG_DIM, size, bg)
    put(d, fit(d, text, size, w - rw), x, y, color, size, bg)


def _foot(d, typing, top, stays):
    """The on-screen keyboard appears or goes (generator): clears only what is below `top` instead of the whole page.
    stays(key): is this part of the page above it? If it is interrupted, the next refresh starts it again."""
    old = DRAWN.get("foot")
    if old is not None and old != typing:
        DRAWN["foot"] = "cut"
        for k in [k for k in DRAWN if k not in ("foot", "view") and not stays(k)]:
            del DRAWN[k]
        while top < NAV_Y:
            h = min(80, NAV_Y - top)
            d.clear_rect(0, top, W, h)
            top += h
            yield
    DRAWN["foot"] = typing


def _keyboard(d):
    yield from KB.draw(d, KB_Y, DRAWN)
    if KB.pressed is not None:                      # take the highlight away again
        KB.pressed = None
        _refresh(150)


def _field(d, key, box, text, hint, active=True, count=None):
    """Input line. Everything is written over the old text: nothing may light up or go dark while typing.
    count: number on the right, red below 0"""
    old, sig = DRAWN.get(key), (box, active, text, hint, count)
    if old == sig:
        return
    DRAWN[key] = sig
    x, y, w, h = box
    if not old or old[0] != box:
        d.rect(x, y, w + 1, h + 1, disp.BLACK, fill=True)
        old = None
    if not old or old[1] != active:
        d.round_frame(x, y, x + w, y + h, 12, disp.ACCENT if active else disp.FG_FAINT)
    t = tail(d, shown(text), "small", w - (60 if count is None else 120))
    hint = fit(d, hint, "small", w - (60 if count is None else 120))
    end = right = x + w - 16
    if count is not None:
        end = right - width(d, str(count), "tiny")
    d.rect(x + 8, y + 12, 12, 34, disp.BLACK, fill=True)        # the cursor in front of a hint
    if t or hint:
        put(d, t or hint, x + 20, y + 15, disp.FG if t else disp.FG_DIM)
    e = x + 20 + width(d, t or hint)
    d.rect(e, y + 12, end - e, 34, disp.BLACK, fill=True)
    if count is not None:
        draw_right(d, str(count), right, y + 18, disp.ALERT_RED if count < 0 else disp.FG_DIM, "tiny")
    if active:                                      # not higher than the text, which then covers it
        d.rect(x + (14 if hint and not t else 22 + width(d, t + "." if t.endswith(" ") else t)), y + 16, 2, 24, disp.ACCENT, fill=True)


def _para(d, key, x, y, text, color=disp.FG):
    """A sentence over the whole width: one line, upright up to two."""
    if not PORTRAIT:
        _line(d, key, x, y, W - 2 * x, text, color)
    elif _new(key, (text, color)):
        lines = wrap(d, text, "small", W - 2 * x)
        for i in range(2):
            _line(d, (key, i), x, y + i * 36, W - 2 * x, " ".join(lines[1:]) if i else lines[0], color)


def _when(ts, cfg):
    """14:05 today, otherwise 24.12."""
    g = cfg.get("general") or {}
    lt = ntp_clock.local_time_from_epoch(ts - ntp_clock._EPOCH_OFFSET, g)
    now = ntp_clock.local_time(cfg)[0]
    if lt[:3] == now[:3]:
        return "{:02d}:{:02d}".format(lt[3], lt[4])
    return "{:02d}.{:02d}.".format(lt[2], lt[1])


def _age(ts):
    if not ts:
        return "never"
    s = int(ntp_clock.unix_time()) - ts
    if s < 90:
        return "now"
    if s < 5400:
        return "{} min".format(s // 60)
    if s < 172800:
        return "{} h".format(s // 3600)
    return "{} d".format(s // 86400)


def _route(hops):
    return "no route yet" if hops is None else "direct" if hops == 0 else "{} hop{}".format(hops, "" if hops == 1 else "s")


# ---------------------------------------------------------------------
def draw(d, name, cfg, full=True):
    if full:
        DRAWN.clear()
    # A sub-page was opened or closed by an action: the parts are elsewhere now
    view = (name, S["chat"], S["contact"], S["share"], S["new"] is not None, S["scan"] is not None, _rep_view(), _set_view(), _con_view(), S["tele"], S["rad"] and S["rad"]["tab"])
    if DRAWN.get("view") not in (None, view):
        DRAWN.clear()
        h = (NAV_Y - TOP) // 4
        for i in range(4):
            d.clear_rect(0, TOP + i * h, W, h)
            yield
    DRAWN["view"] = view
    KB.layout = app._chat(cfg).get("layout", "de")
    if name == "chats":
        yield from (_share(d) if S["share"] else _conversation(d, cfg) if S["chat"] else _scan(d) if S["scan"] else _new_channel(d) if S["new"] else _chats(d, cfg))
    elif name == "contacts":
        yield from (_share(d) if S["share"] else _scan(d) if S["scan"] else _repeater(d, cfg) if S["rep"] else _values(d, cfg) if S["tele"] else _contact(d, cfg) if S["contact"] else _contacts(d, cfg))
    elif name == "map":
        yield from _map(d)
    elif name == "node":
        yield from (_setting(d) if _open() else _settings(d)) if S["set"] else _connection(d) if S["con"] else _radio(d, cfg) if S["rad"] else _node(d, cfg)


def touch(name, x, y, cfg):
    S.update(touched=hal.ticks_ms(), sel=None, c_sel=None)
    if name == "chats":
        if S["share"]:
            return _touch_share(x, y)
        return _touch_conversation(x, y) if S["chat"] else _touch_scan(x, y) if S["scan"] else _touch_new(x, y) if S["new"] else _touch_chats(x, y)
    if name == "contacts":
        return _touch_share(x, y) if S["share"] else _touch_scan(x, y) if S["scan"] else _touch_repeater(x, y) if S["rep"] else _touch_values(x, y) if S["tele"] else _touch_contact(x, y) if S["contact"] else _touch_contacts(x, y)
    if name == "map":
        return _touch_map(x, y)
    if name == "node" and S["con"]:
        return _touch_connection(x, y)
    if name == "node" and S["rad"]:
        return _touch_radio(x, y)
    if name == "node":
        return _touch_node(x, y) if not S["set"] else _touch_setting(x, y) if _open() else _touch_settings(x, y)
    return False


# ---------------------------------------------------------------------
# Clock page, right side (upright: below the time): node (tap: page Node) and latest messages (tap: conversation)
# ---------------------------------------------------------------------
CC_ROWS, CC_ROW_H = 3, 86
CC_CHATS = []                               # chats of the rows on the screen
_CC = {"key": None, "node": None, "msgs": ()}
AMBER, RED = 0xF5B942, 0xFF5555
CC_STATE = {"online": ("Online", disp.UP), "connecting": ("Connecting ...", AMBER), "loading": ("Loading ...", AMBER),
            "displaced": ("In use elsewhere", RED), "lost": ("Not reachable", RED), "off": ("No node", disp.FG_DIM)}


def _latest():
    """The latest received messages of all chats: [(chat id, name, message, unread)]"""
    M = app.M
    # Before the first connection the channels are not known: then everything that is stored
    ids = M.chat_list() if M.channels else list(M.store.chats)
    found = []
    for cid in ids:
        c = M.store.chats.get(cid)
        n = 0
        for m in reversed(c["msgs"] if c else ()):
            if not m["own"]:
                found.append((m["id"], cid, m, m["id"] > c["read"] and c["unread"] > 0))
                n += 1
                if n == CC_ROWS:
                    break
    found.sort(key=lambda f: -f[0])
    return [(cid, M.chat_name(cid) or M.store.chats[cid]["name"] or "Channel", m, new) for _i, cid, m, new in found[:CC_ROWS]]


def _node_facts():
    """-> (name, state, colour, battery or None, lines)"""
    M = app.M
    label, color = CC_STATE.get(M.state, CC_STATE["off"])
    if M.state == "off":
        return "MeshCore", label, color, None, ("Enter its address in the web", "interface, page Node")
    if M.state in ("lost", "displaced"):
        lines = ("Trying again ...", "") if M.state == "lost" else ("Another network client is", "using the node")
        return M.info.get("name") or "MeshCore", label, color, None, lines
    now = int(ntp_clock.unix_time())
    heard = sum([1 for c in M.contacts.values() if c["seen"] and now - c["seen"] < 86400])
    lines = ("{} contacts, {} heard today".format(len(M.contacts), heard) if M.contacts else "",
             "Messages could not be saved" if M.store.error else "")
    bat = M.battery if M.online and M.battery and M.battery[1] is not None else None       # 0 V = node without a battery
    return M.info.get("name") or "MeshCore", label, color, bat, lines


def clock_cards(d, cfg, full):
    if full:
        DRAWN.clear()
        _CC["key"] = None
    M = app.M
    hide = display_lock.hides_messages(cfg)
    key = (M.ver, hal.ticks_ms() // 10000, hide)          # the page is refreshed every second, the contacts are many
    if _CC["key"] != key:
        _CC.update(key=key, node=_node_facts(), msgs=[] if hide else _latest())
        yield
    # ---- node
    x, y, w, h = CC_NODE
    if _new("cc_node", _CC["node"]):
        name, label, color, bat, lines = _CC["node"]
        d.round_rect(x, y, x + w, y + h, 16, CARD)
        d.round_rect(x, y + 14, x + 6, y + h - 14, 3, color)
        yield
        # battery: outline, filled from the bottom
        bx, by, bw, bh = x + 36, y + 44, 64, 124
        pct = max(0, min(100, bat[1])) if bat else 0
        bcol = disp.UP if pct >= 40 else AMBER if pct >= 15 else RED
        d.round_rect(bx + 18, by - 12, bx + bw - 18, by + 6, 5, disp.FG_FAINT)
        d.round_rect(bx, by, bx + bw, by + bh, 12, disp.FG_FAINT)
        d.round_rect(bx + 4, by + 4, bx + bw - 4, by + bh - 4, 9, CARD)
        yield
        if bat:
            fh = max(6, (bh - 16) * pct // 100)
            d.rect(bx + 8, by + bh - 8 - fh, bw - 16, fh, bcol, fill=True)
        tx = bx + bw + 32
        tw = x + w - 24 - tx
        rw = 0
        if bat:
            t = "{} %  {:.2f} V".format(pct, bat[0])
            rw = width(d, t) + 16
            draw_right(d, t, x + w - 24, y + 20, disp.FG_DIM, "small", CARD)
            yield
        put(d, fit(d, shown(name), "small", tw - rw), tx, y + 20, disp.ACCENT, "small", CARD)
        yield
        d.text(label, tx, y + 58, color, size=d.fit_size(label, "large", tw), bg=CARD)
        yield
        for i, t in enumerate(lines):
            put(d, fit(d, t, "small", tw), tx, y + 124 + i * 34, disp.FG_DIM, "small", CARD)
            yield
    # ---- latest messages
    x, y, w, h = CC_MSG
    if _new("cc_box", 1):
        d.round_rect(x, y, x + w, y + h, 16, CARD)
        yield
        d.text("LATEST MESSAGES", x + 28, y + 16, disp.ACCENT, size="small", bg=CARD)
        yield
    msgs = _CC["msgs"]
    CC_CHATS[:] = [m[0] for m in msgs]
    for i in range(CC_ROWS):
        ry = CC_ROW_Y + i * CC_ROW_H
        if i >= len(msgs):
            text = "No messages yet" if i == 0 else ""
            if hide:
                n = M.unread()[0]
                text = (("{} new message{}".format(n, "" if n == 1 else "s") if n else "No new messages"), "Tap here to unlock", "")[min(i, 2)]
            if _new(("cc", i), text):
                d.rect(x + 12, ry, w - 24, CC_ROW_H - 4, CARD, fill=True)
                if text:
                    d.text(text, x + 28, ry + 20, disp.FG_DIM, size="small", bg=CARD)
                yield
            continue
        cid, name, m, new = msgs[i]
        when = _when(m["ts"], cfg)
        if not _new(("cc", i), (m["id"], name, when, new)):
            continue
        d.rect(x + 12, ry, w - 24, CC_ROW_H - 4, CARD, fill=True)
        d.hline(x + 28, ry, w - 52, gfx.CARD_LINE)
        if new:
            d.rect(x + 12, ry + 10, 5, CC_ROW_H - 24, disp.ACCENT, fill=True)
        yield
        draw_right(d, when, x + w - 24, ry + 12, disp.FG_DIM, "tiny", CARD)
        put(d, fit(d, shown(name), "small", w - 170), x + 28, ry + 8, disp.FG_DIM, "small", CARD)
        yield
        put(d, fit(d, shown(P.cut(m["text"], 120)), "small", w - 52), x + 28, ry + 42, disp.FG if new else disp.FG_DIM, "small", CARD)
        yield


def touch_clock(x, y, locked=False):
    """locked: only which page is wanted, nothing is opened or marked as read."""
    if gfx.hit(CC_NODE, x, y, 6):
        return "goto", "node"
    if not gfx.hit(CC_MSG, x, y, 6):
        return False
    i = (y - CC_ROW_Y) // CC_ROW_H
    if not locked and 0 <= i < len(CC_CHATS) and CC_CHATS[i] in app.M.chat_list():
        open_chat(CC_CHATS[i])
        S["keep"] = True
    return "goto", "chats"


# ---------------------------------------------------------------------
# List of chats
# ---------------------------------------------------------------------
ROW_H = 80
SELECTED = 0x4A4030                         # row chosen with the arrow keys


def _preview(cid):
    c = app.M.store.chats.get(cid)
    if not c or not c["msgs"]:
        return "No messages yet", None, 0, False
    m = c["msgs"][-1]
    return ("Me: " if m["own"] else "") + shown(P.cut(m["text"], 120)), m["ts"], c["unread"], c["mention"]


def _pages(n, rows, key):
    last = max(0, (n - 1) // rows)
    S[key] = max(0, min(S[key], last))
    return last


def _side(d, page, last, side, count=""):
    """Buttons to page through a list, number of the page, number of entries"""
    _button(d, "up", side[0], "Up", off=page == 0)
    _button(d, "down", side[1], "Down", off=page >= last)
    x, y, w = (244, side[0][1] + (2 if count else 18), 148) if PORTRAIT else (SIDE_X, TOP + 224, SIDE_W)
    _line(d, "page", x, y, w, "{} / {}".format(page + 1, last + 1), disp.FG_DIM)
    if count:
        _line(d, "count", x, y + 32, w, count, disp.FG_DIM)


def _chats(d, cfg):
    M = app.M
    ids = M.chat_list()
    last = _pages(len(ids), ROWS, "page")
    _side(d, S["page"], last, SIDE)
    yield
    _button(d, "all", SIDE[2], "All read", off=not M.unread()[0])
    _button(d, "add", ADD, "+ Channel", off=not M.online)
    yield
    first = S["page"] * ROWS
    for i in range(ROWS):
        y = TOP + 6 + i * ROW_H
        cid = ids[first + i] if first + i < len(ids) else None
        if cid is None:
            text = ""
            if not ids and i == 0:
                text = shown(M.text) if M.state != "online" else "No channels on the node"
            if _new(("row", i), text):
                d.clear_rect(16, y, LIST_W + 8, ROW_H - 6)
                if text:
                    put(d, fit(d, text, "small", LIST_W - 40), 40, y + 24, disp.FG_DIM)
                yield
            continue
        text, ts, unread, mention = _preview(cid)
        dm = mesh_store.is_dm(cid)
        sig = (cid, M.chat_name(cid), text, _when(ts, cfg) if ts else "", unread, mention, first + i == S["sel"], dm and M.is_fav(M.contact_of(cid)))
        if not _new(("row", i), sig):
            continue
        bg = SELECTED if sig[6] else CARD
        d.rect(16, y, LIST_W, ROW_H - 6, bg, fill=True)
        d.rect(16, y, 6, ROW_H - 6, disp.ACCENT if unread else disp.UP if dm else disp.FG_FAINT, fill=True)
        yield
        xr = 16 + LIST_W - 20
        if sig[3]:
            draw_right(d, sig[3], xr, y + 8, disp.FG_DIM, "tiny", bg)
        if sig[7]:
            _star(d, 51, y + 21)
        put(d, fit(d, shown(sig[1]), "small", LIST_W - (190 if sig[7] else 160)), 70 if sig[7] else 40, y + 7, disp.FG, "small", bg)
        yield
        room = LIST_W - 60
        if unread:
            left = gfx.chip(d, xr, y + 34, ("@ " if mention else "") + str(unread), disp.ACCENT)
            room = left - 60
        put(d, fit(d, text, "small", room), 40, y + 39, disp.FG if unread else disp.FG_DIM, "small", bg)
        yield


def _touch_chats(x, y):
    M = app.M
    ids = M.chat_list()
    if x >= LIST_END or y >= SIDE[2][1] - 4 and PORTRAIT:
        for i, step in ((0, -1), (1, 1)):
            if gfx.hit(SIDE[i], x, y, 6):
                S["page"] += step
                _pages(len(ids), ROWS, "page")
                return True
        if gfx.hit(SIDE[2], x, y, 6):
            M.read_all()
            return True
        if gfx.hit(ADD, x, y, 6) and M.online:
            start_new()
            return "full"
        return False
    i = (y - TOP - 6) // ROW_H
    n = S["page"] * ROWS + i
    if 0 <= i < ROWS and n < len(ids):
        open_chat(ids[n])
        return "full"
    return False


# ---------------------------------------------------------------------
# Conversation
# ---------------------------------------------------------------------
HEAD_H = 24
TEXT_H = 30
GAP = 10
BACK = (16, TOP + 6, 120, 54)
ROUND = 8                                   # corners of the messages; the buttons have 14


def _input_y():
    return (KB_Y if S["typing"] else NAV_Y) - BTN_H - 6


def _area_h():
    return _input_y() - 6 - AREA_Y


def _split(m, dm):
    """-> (sender, text); in channels the name stands in front of the text"""
    if m["own"]:
        return "Me", m["text"]
    if not dm:
        i = m["text"].find(": ")
        if 0 < i <= 40:
            return m["text"][:i], m["text"][i + 2:]
    return m["from"], m["text"]


def _status(m):
    if m["own"]:
        s = {"pending": "sending ...", "delivered": "delivered", "unconfirmed": "not confirmed", "failed": "not sent"}.get(m["status"], "sent")
        if m["note"] and m["status"] in ("delivered", "failed"):
            s += " (" + m["note"] + ")"
        n = m.get("reps")
        if n == 0:
            s += ", no repeater heard"
        elif n and not (m["status"] == "delivered" and m["note"][:5] != "flood"):       # there the route already says it
            s += ", {} repeater{}".format(n, "" if n == 1 else "s")
        if m["status"] in ("unconfirmed", "failed"):
            s += " - tap to resend" if PORTRAIT else " - tap to send again"
        return s
    out = _route(m["hops"]) if m["hops"] is not None else ""
    if m["snr"] is not None:
        out += (", " if out else "") + "SNR {:.1f}".format(m["snr"])
    return out


def _rows(d, msgs, dm, cfg, need):
    """Rows of the newest messages until `need` pixels are filled, from the bottom to the top (generator, fills _BUF).
    Row: (height, kind, own, width, left, right, color, message)"""
    del _BUF[:]
    h = 0
    for m in reversed(msgs):
        sender, text = _split(m, dm)
        lines = _LAYOUT.get(m["id"])
        if lines is None:
            lines = _LAYOUT[m["id"]] = wrap(d, shown(text), "small", TEXT_W)
            yield
        left, right = shown(sender) + "   " + _when(m["ts"], cfg), _status(m)
        left = fit(d, left, "tiny", TEXT_W // 2)
        right = fit(d, right, "tiny", MSG_R - 88 - width(d, left, "tiny"))
        w = max([width(d, ln) for ln in lines] + [width(d, left, "tiny") + width(d, right, "tiny") + 40]) + 32
        col = disp.ALERT_RED if m["status"] == "failed" else disp.AMBER if m["status"] == "unconfirmed" or m["mention"] else disp.FG_DIM
        for i, ln in enumerate(reversed(lines)):
            _BUF.append((TEXT_H, "text" if i else "end", m["own"], w, ln, "", disp.FG, m))
        _BUF.append((HEAD_H, "head", m["own"], w, left, right, col, m))
        _BUF.append((GAP, "gap", False, 0, "", "", 0, None))
        h += len(lines) * TEXT_H + HEAD_H + GAP
        if h >= need:
            break
    S["total"] = h


_BUF = []


def _conversation(d, cfg):
    M = app.M
    cid = S["chat"]
    dm = mesh_store.is_dm(cid)
    chat = M.store.chats.get(cid)
    msgs = list(chat["msgs"]) if chat else []
    if chat and chat["unread"] and S["scroll"] == 0 and hal.ticks_diff(hal.ticks_ms(), S["touched"] or 0) < READ_MS:
        M.read(cid)
    # head
    _button(d, "back", BACK, "Back")
    if dm:
        c = M.contact_of(cid)
        info = (P.TYPES.get(c["type"], "") + ", " + _route(c["hops"])) if c else "unknown sender"
        room = c is not None and c["type"] == P.ROOM
        if room:
            _button(d, "login", QR_BTN, "Room" if M.repeaters.session(c["key"])["role"] else "Log in")
    else:
        info = "Channel"
        gone = M.slot_of(cid) is None
        _button(d, "qr", QR_BTN, "QR code", off=gone)
        ask = _asks(("channel", cid))
        off = gone or not M.online
        _button(d, "del", DEL_BTN, "Really?" if ask else "Delete", active=ask, color=None if off else disp.ALERT_RED, off=off)
        t = _toast()
        info = "Key and messages will be gone" if ask else fit(d, t[0], "small", TITLE_W - 124 if PORTRAIT else 420) if t else "Channel"
    _line(d, "title", 160, TOP + 20, TITLE_W if PORTRAIT or dm and not room else TITLE_W - (148 if dm else 296), shown(M.chat_name(cid)), disp.ACCENT,
          right=info if M.online else shown("not connected"))
    yield
    area = _area_h()
    top = KB_Y - BTN_H - 12                             # end of the messages above the keyboard
    yield from _foot(d, S["typing"], top, lambda k: k[1] + k[2] <= top if k[0] == "msg" else k in C_HEAD)
    yield from _input(d, cid)
    if S["typing"]:
        yield from _keyboard(d)
    # messages
    yield from _rows(d, msgs, dm, cfg, S["scroll"] + area + 200)
    S["scroll"] = max(0, min(S["scroll"], S["total"] - area))
    _button(d, "older", OLDER, "Older", off=S["scroll"] >= S["total"] - area)
    _button(d, "newer", NEWER, "Newer", off=S["scroll"] == 0)
    yield
    y = AREA_Y + min(area, S["total"]) + S["scroll"]
    view = []
    for r in _BUF:
        y -= r[0]
        if y < AREA_Y:
            break
        if y + r[0] <= AREA_Y + area:
            view.append((y, r))
    view.reverse()
    # The rows and the free space between them cover the whole area. So a row replaces what was at its place, nothing is cleared before.
    cells, at = [], AREA_Y
    if not msgs:
        cells, at = [(at, 60, "empty")], at + 60
    for yy, r in view:
        if r[1] != "gap":
            at = _free(cells, at, yy)
            cells.append((yy, r[0], r))
            at += r[0]
    _free(cells, at, AREA_Y + area)
    valid = set([("msg", yy, hh) for yy, hh, _r in cells])
    for k in [k for k in DRAWN if k[0] == "msg" and k not in valid]:
        del DRAWN[k]
    HITS[:] = [(yy, r[0], r[7]) for yy, r in view if r[7] is not None]
    for yy, hh, r in cells:
        if not _new(("msg", yy, hh), r if isinstance(r, str) else r[1:7]):
            continue
        if isinstance(r, str):
            d.clear_rect(0, yy, AREA_W, hh)
            if r:
                put(d, "No messages yet", 40, yy + 20, disp.FG_DIM)
            yield
            continue
        _h, kind, own, w, left, right, col, m = r
        x = MSG_R - w if own else 16
        bg = OWN if own else CARD
        d.clear_rect(0, yy, x, hh)
        d.clear_rect(x + w, yy, AREA_W - x - w, hh)
        if kind == "text":
            d.rect(x, yy, w, hh, bg, fill=True)
        else:                                           # round at the top or at the bottom of the message
            d.clear_rect(x, yy if kind == "head" else yy + hh - ROUND, w, ROUND)
            d.round_rect(x, yy, x + w - 1, yy + hh - 1, ROUND, bg)
            d.rect(x, yy + (ROUND if kind == "head" else 0), w, hh - ROUND, bg, fill=True)
        if kind == "head":
            put(d, left, x + 16, yy + 4, disp.ACCENT if not own else disp.FG_DIM, "tiny", bg)
            draw_right(d, right, x + w - 16, yy + 4, col, "tiny", bg)
        else:
            put(d, left, x + 16, yy + 1, col, "small", bg)
        yield


C_HEAD = ("back", "login", "qr", "del", "title", "older", "newer")


def _free(cells, a, b):
    """Free space from a to b, in pieces that are drawn quickly"""
    while a < b:
        h = min(150, b - a)
        cells.append((a, h, ""))
        a += h
    return b


def _input(d, cid):
    M = app.M
    y = _input_y()
    why = M.can_write(cid)
    if S["ask"] is not None:
        if "extra" not in DRAWN:
            d.rect(16, y, SIDE_X - 27, BTN_H + 1, disp.BLACK, fill=True)
        _button(d, "field", (16, y, ASK_W, BTN_H), "Send this message again?", off=True)
        _button(d, "extra", (ASK_W + 28, y, SIDE_X - ASK_W - 40, BTN_H), "Send again", active=True)
        yield
        _button(d, "send", (SIDE_X, y, SIDE_W, BTN_H), "Cancel")
        yield
        return
    DRAWN.pop("extra", None)
    text = DRAFTS.get(cid, "")
    left = M.max_bytes(cid) - len(text.encode())
    usb = bool(usb_keyboard.STATE["device"]) and not why
    hint = shown(why) if why else "Write, with your position" if M.place(cid) else "Tap here to write"
    focus = S["typing"] or usb
    _field(d, "field", (16, y, SIDE_X - 28, BTN_H), text, "" if focus else hint, focus, left)
    yield
    ready = bool(text.strip()) and not why and left >= 0
    _button(d, "send", (SIDE_X, y, SIDE_W, BTN_H), "Send", active=ready, off=not ready)
    yield


def _send(cid):
    M = app.M
    text = DRAFTS.get(cid, "").strip()
    if not text or M.can_write(cid) or len(text.encode()) > M.max_bytes(cid):
        return
    DRAFTS.pop(cid, None)
    S["scroll"] = 0
    KB.reset()
    _run(M.send(cid, text), page=False)


def _touch_conversation(x, y):
    M = app.M
    cid = S["chat"]
    iy = _input_y()
    if S["typing"] and y >= KB_Y:
        key = KB.touch(x, y, KB_Y)
        if key == "DONE":
            _send(cid)
        elif key == "CLOSE":
            S["typing"] = False
        elif key:
            DRAFTS[cid] = KB.apply(key, DRAFTS.get(cid, ""))
        return True
    if iy - 6 <= y < iy + BTN_H + 6:
        if S["ask"] is not None:
            if ASK_W + 20 <= x < SIDE_X - 6:
                _run(M.resend(cid, S["ask"]), page=False)
            S["ask"] = None
            DRAWN.pop("field", None)
        elif x >= SIDE_X - 6:
            _send(cid)
        elif not S["typing"] and not M.can_write(cid):
            S["typing"] = True
            KB.reset(shift=not DRAFTS.get(cid))
        return True
    if gfx.hit(BACK, x, y, 6):
        _close_chat()
        return "full"
    c = M.contact_of(cid) if mesh_store.is_dm(cid) else None
    if c and c["type"] == P.ROOM and gfx.hit(QR_BTN, x, y, 4):
        _close_chat()
        S.update(contact=c["key"], sure=None, scan=None, tele=False, keep=True)
        _manage()
        return "goto", "contacts"
    if not mesh_store.is_dm(cid) and gfx.hit(QR_BTN, x, y, 4):
        if M.slot_of(cid) is None:
            return False
        S["share"] = cid
        return "full"
    if not mesh_store.is_dm(cid) and gfx.hit(DEL_BTN, x, y, 4):
        slot = M.slot_of(cid)
        if slot is None or not M.online:
            return False
        if _sure(("channel", cid)):
            _delete(cid, slot)
        return True
    step = _area_h() - 60
    if gfx.hit(OLDER, x, y, 3):
        S["scroll"] += step
        return True
    if gfx.hit(NEWER, x, y, 3):
        S["scroll"] = max(0, S["scroll"] - step)
        return True
    if x >= AREA_W:
        return False
    for yy, h, m in HITS:
        if yy <= y < yy + h:
            if m["own"]:
                if m["status"] in ("failed", "unconfirmed"):
                    S["ask"] = m["id"]
                    return True
            elif not mesh_store.is_dm(cid) and not M.can_write(cid):
                name = _split(m, False)[0]              # answer: address the sender
                if name and not DRAFTS.get(cid, "").strip():
                    DRAFTS[cid] = "@[{}] ".format(name)
                    S["typing"] = True
                    KB.reset(shift=True)
                    return True
            break
    return False


def _delete(cid, slot):
    M = app.M

    async def job():
        ok, text = await M.delete_channel(slot)
        if ok:
            DRAFTS.pop(cid, None)
            if S["chat"] == cid:
                _close_chat()
        else:
            S["toast"] = (shown(text), ok, hal.ticks_add(hal.ticks_ms(), 6000))
        _refresh()
    app.JOBS.append(job())


# ---------------------------------------------------------------------
# New channel
# ---------------------------------------------------------------------

def start_new():
    S["new"] = {"name": "", "private": True, "busy": False}
    S["toast"] = None
    KB.reset("Create")


def _new_name():
    """Name as it will be created. Open channels: # and small letters, otherwise others would get another key."""
    n = S["new"]
    name = n["name"].strip()
    if n["private"] or not name.lstrip("#"):
        return name
    if name.lstrip("#").lower() == "public":
        return "Public"
    return "#" + "".join([_small(c) for c in name.lstrip("#").replace(" ", "-")])


def _small(c):
    return {"Ä": "ä", "Ö": "ö", "Ü": "ü"}.get(c) or c.lower()


def _new_channel(d):
    n = S["new"]
    name = _new_name()
    ready = bool(name) and len(name.encode()) <= 31 and not n["busy"] and app.M.online
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, W - 380 if not PORTRAIT else 540, "New channel", disp.ACCENT)
    yield
    _field(d, "n_field", N_FIELD, n["name"], "Name")
    yield
    _button(d, "n_ok", N_CREATE, "Create", active=ready, off=not ready)
    _button(d, "n_private", N_KINDS[0], "Private, with QR code", active=n["private"])
    _button(d, "n_open", N_KINDS[1], "Open, by its name", active=not n["private"])
    _button(d, "n_scan", N_SCAN, "Scan a QR code", off=scanner.camera is None)
    yield
    if n["private"]:
        a, b = "Gets a random key. Only those you give the QR code to can read and write.", ""
    elif name == "Public":
        a, b = "Public is the world-wide channel of MeshCore, everybody reads it.", ""
    else:
        a, b = "Everybody who knows the name can read and write.", "It will be called " + name if name else ""
    if len(name.encode()) > 31:
        b = "The name is too long"
    t = _toast()
    if n["busy"]:
        b = "Please wait ..."
    elif t:
        b = t[0]
    _para(d, "n_a", 24, N_TEXT, a, disp.FG_DIM)
    _para(d, "n_b", 24, N_TEXT + (84 if PORTRAIT else 38), shown(b), disp.AMBER if t or len(name.encode()) > 31 else disp.FG_DIM)
    yield
    yield from _keyboard(d)


def _create():
    n, M = S["new"], app.M
    name = _new_name()
    if n["busy"] or not name or len(name.encode()) > 31 or not M.online:
        return
    n["busy"] = True
    S["toast"] = None

    async def job():
        ok, text = await M.create_channel(name, "", n["private"])
        n["busy"] = False
        if ok and S["new"] is n and M.created:          # nobody has left the page in the meantime
            S["new"] = None
            open_chat(M.created)
            S["share"] = M.created
        elif not ok:
            S["toast"] = (shown(text), ok, hal.ticks_add(hal.ticks_ms(), 6000))
        _refresh()
    app.JOBS.append(job())


def _new_key(key):
    """Key of the on-screen keyboard."""
    if key == "DONE":
        _create()
    elif key == "CLOSE":
        S["new"] = None
        return "full"
    elif key and not S["new"]["busy"]:
        S["new"]["name"] = KB.apply(key, S["new"]["name"])[:40]
    return True


def _touch_new(x, y):
    if y >= KB_Y:
        return _new_key(KB.touch(x, y, KB_Y))
    if gfx.hit(BACK, x, y, 6):
        return _new_key("CLOSE")
    if gfx.hit(N_CREATE, x, y, 6):
        _create()
        return True
    if gfx.hit(N_SCAN, x, y, 4) and scanner.camera and not S["new"]["busy"]:
        start_scan()
        return "full"
    for i, box in enumerate(N_KINDS):
        if gfx.hit(box, x, y, 4) and not S["new"]["busy"]:
            S["new"]["private"] = i == 0
            return True
    return False


# ---------------------------------------------------------------------
# Add a channel or a contact: read the QR code with the camera
# ---------------------------------------------------------------------

def start_scan(what="channel"):
    s = S["scan"] = {"what": what, "state": "run", "kind": 0, "name": "", "key": b"", "text": ""}
    S["toast"] = None

    def alive():
        return S["scan"] is s and s["state"] == "run"

    def visible():                                  # the page is drawn and nothing else is in its place
        return alive() and DRAWN.get("scan_box") == 1

    def found(text):
        try:
            s["kind"], s["name"], s["key"] = P.parse_link(text)
            if s["kind"] and what == "channel":
                raise ValueError("This is a contact: please add it on the page Contacts")
            if not s["kind"] and what == "contact":
                raise ValueError("This is a channel: please add it on the page Chats")
        except ValueError as e:                     # another code: say so and go on
            if s["text"] != str(e):
                s["text"] = str(e)
                _refresh()
            return False
        s.update(state="found", text="")
        return True

    async def job():
        why = await scanner.scan(M5.Lcd, lambda: (SCAN_X, SCAN_Y), alive, visible, found)
        if s["state"] == "run":
            s.update(state="end", text=why)
        _refresh()
    app.JOBS.append(job())


def _scan(d):
    s, M = S["scan"], app.M
    _button(d, "back", SCAN_BACK, "Back")
    run, found = s["state"] == "run", s["state"] in ("found", "busy")
    if _new("scan_dark", run):
        d.rect(SCAN_X, SCAN_Y, scanner.W, scanner.H, CARD, fill=True)
    DRAWN["scan_box"] = 1                           # from now on the camera may draw there
    yield
    w = W - SCAN_TX - 24
    _line(d, "title", SCAN_TX, SCAN_TY, w, ("Channel found" if s["what"] == "channel" else P.TYPES[s["kind"]] + " found") if found else "Scan a QR code", disp.ACCENT)
    if found:
        key = s["key"]
        a, b = shown(s["name"]), "Key " + P.hexs(key)[:8] + " ..."
        note = "Please wait ..." if s["state"] == "busy" else "" if M.online else "not connected to the node"
    else:
        a, b = ("Hold the code of the {} in front of the".format(s["what"]), "camera, completely in the picture.") if run else ("The camera is off.", "")
        note = s["text"]
    t = _toast()
    _line(d, "s_a", SCAN_TX, SCAN_TY + 56, w, a)
    _line(d, "s_b", SCAN_TX, SCAN_TY + 94, w, b, disp.FG_DIM if found else disp.FG)
    _line(d, "s_note", SCAN_TX, SCAN_TY + 158, w, t[0] if t else shown(note), disp.AMBER)
    yield
    if found:
        off = s["state"] == "busy" or not M.online
        _button(d, "s_add", SCAN_ADD, "Add " + s["what"], active=not off, off=off)
    elif _new("s_add", None):
        d.clear_rect(*SCAN_ADD)
    if not run:
        _button(d, "s_again", SCAN_AGAIN, "Scan again", off=s["state"] == "busy")
    elif _new("s_again", None):
        d.clear_rect(*SCAN_AGAIN)
    yield


def _join():
    s, M = S["scan"], app.M
    if s["state"] != "found" or not M.online:
        return
    s["state"] = "busy"
    S["toast"] = None
    name, key = s["name"], s["key"]

    async def job():
        if s["what"] == "contact":
            ok, text = await M.add_contact(s["kind"], name, P.hexs(key))
            s["state"] = "found"
            if ok and S["scan"] is s:
                S.update(scan=None, contact=P.hexs(key), sure=None)
            else:
                S["toast"] = (shown(text), ok, hal.ticks_add(hal.ticks_ms(), 6000))
            _refresh()
            return
        ok, text = await M.create_channel(name, P.hexs(key))
        s["state"] = "found"
        if ok and S["scan"] is s and M.created:
            S.update(scan=None, new=None)
            open_chat(M.created)
        elif not ok:
            S["toast"] = (shown(text), ok, hal.ticks_add(hal.ticks_ms(), 6000))
        _refresh()
    app.JOBS.append(job())


def _key_scan(k):
    s = S["scan"]
    if k == "ESC":
        S["scan"] = None
        return "full"
    if k == "ENTER" and s["state"] == "found":
        _join()
        return True
    if k == "ENTER" and s["state"] == "end":
        start_scan(s["what"])
        return "full"
    return False


def _touch_scan(x, y):
    s = S["scan"]
    if gfx.hit(SCAN_BACK, x, y, 8):
        return _key_scan("ESC")
    if gfx.hit(SCAN_ADD, x, y, 6) and s["state"] == "found":
        _join()
        return True
    if gfx.hit(SCAN_AGAIN, x, y, 6) and s["state"] in ("found", "end"):
        start_scan(s["what"])
        return "full"
    return False


# ---------------------------------------------------------------------
# QR code of a channel or of the own contact
# ---------------------------------------------------------------------
QR_SIZE = 556
_QR = {"link": None, "rows": None}


def _share(d):
    M = app.M
    cid = S["share"]
    me = cid == "me"
    link = M.own_link() if me else M.channel_link(cid)
    if link and _QR["link"] != link:
        _QR["rows"] = yield from qr.matrix(link.encode())
        _QR["link"] = link
    rows = _QR["rows"] if link else ()
    if _new("qr", link):
        for k in [k for k in DRAWN if isinstance(k, tuple) and k[0] == "q"]:
            del DRAWN[k]
        # Always black on white, whatever the colour scheme: many readers do not take inverted codes
        d.target.fillRect(QR_X, QR_Y, QR_SIZE, QR_SIZE, 0xFFFFFF if link else 0)
        yield
    n = len(rows)
    if n:
        c = QR_SIZE // (n + 8)                          # 4 modules of white border on each side
        x0, y0 = QR_X + (QR_SIZE - n * c) // 2, QR_Y + (QR_SIZE - n * c) // 2
        for i, r in enumerate(rows):
            if not _new(("q", i), 1):
                continue
            a = 0
            while a < n:
                b = a
                while b < n and r[b]:
                    b += 1
                if b > a:
                    d.target.fillRect(x0 + a * c, y0 + i * c, (b - a) * c, c, 0)
                a = b + 1
            yield
    x, y = SHARE_X, SHARE_Y
    w = W - x - 24
    _button(d, "back", SHARE_BACK, "Back")
    if me:
        name = shown(M.info["name"]) if link else shown("not connected to the node")
    else:
        name = shown(M.chat_name(cid)) if link else "The channel does not exist any more"
    _line(d, "title", x, y, w, name, disp.ACCENT)
    yield
    if me:
        key = P.unhex(M.info["key"]) if link else b""
    else:
        slot = M.slot_of(cid)
        key = M.channels[slot]["key"] if link else b""
    lines = ("Scan this code with the MeshCore app", "to add me as a contact." if me else "to join the channel.", "")
    if me:
        lines += ("It contains the name and the public", "key of this node, nothing secret.")
    elif key == P.PUBLIC_KEY or name.startswith("#"):
        lines += ("The channel is open: everybody who", "knows its name can read it.")
    else:
        lines += ("The code contains the key: everybody", "who has it can read and write.")
    for i, t in enumerate(lines if link else ()):
        _line(d, ("st", i), x, y + (46 if PORTRAIT else 56) + i * 38, w, t, disp.FG if i < 2 else disp.FG_DIM)
        yield
    if link:
        y += 250 if PORTRAIT else 280
        _line(d, "k0", x, y, w, "Public key" if me else "Key", disp.FG_DIM)
        for i in range(0, len(key), SHARE_KEY):
            _line(d, ("k", i), x, y + 38 + i // SHARE_KEY * 34, w, P.hexs(key[i:i + SHARE_KEY]))


def _touch_share(x, y):
    if gfx.hit(SHARE_BACK, x, y, 10):
        S["share"] = None
        return "full"
    return False


# ---------------------------------------------------------------------
# USB keyboard: names of the keys in usb_keyboard.py
# ---------------------------------------------------------------------
def _edit(k, text):
    """Text after a key, None = the key does not write."""
    if k == "BACKSPACE":
        return text[:-1]
    if k == "WORD":
        cut = text.rstrip().rfind(" ")
        return text[:cut + 1] if cut >= 0 else ""
    return text + k if len(k) == 1 else None


def _choose(k, sel, n, rows):
    """Row after an arrow key, None = no such key."""
    step = {"UP": -1, "DOWN": 1, "PGUP": -rows, "PGDN": rows, "HOME": -n, "END": n}.get(k)
    if step is None or not n:
        return None
    return max(0, min(n - 1, sel + step)) if sel is not None else n - 1 if k == "END" else 0


def key(name, k):
    S["touched"] = hal.ticks_ms()
    if name in ("chats", "contacts"):
        if S["share"]:
            if k in ("ESC", "ENTER"):
                S["share"] = None
                return "full"
            return False
        if S["scan"]:
            return _key_scan(k)
    if name == "chats":
        return _key_conversation(k) if S["chat"] else _key_new(k) if S["new"] else _key_chats(k)
    if name == "contacts":
        return _key_repeater(k) if S["rep"] else _key_values(k) if S["tele"] else _key_contact(k) if S["contact"] else _key_contacts(k)
    if name == "map":
        return _key_map(k)
    if name == "node" and S["set"]:
        return _key_setting(k)
    if name == "node" and S["con"]:
        return _key_connection(k)
    if name == "node" and S["rad"] and k == "ESC":
        S["rad"] = None
        return "full"
    return False


def _key_chats(k):
    ids = app.M.chat_list()
    n = _choose(k, S["sel"], len(ids), ROWS)
    if n is not None:
        S.update(sel=n, page=n // ROWS)
        return True
    if k == "ENTER" and S["sel"] is not None and S["sel"] < len(ids):
        open_chat(ids[S["sel"]])
        return "full"
    return False


def _key_conversation(k):
    M = app.M
    cid = S["chat"]
    if k == "ESC":
        if S["ask"] is not None:
            S["ask"] = None
            DRAWN.pop("field", None)
            return True
        if S["typing"]:
            S["typing"] = False
            return True
        _close_chat()
        return "full"
    if k == "ENTER":
        if S["ask"] is not None:
            _run(M.resend(cid, S["ask"]), page=False)
            S["ask"] = None
            DRAWN.pop("field", None)
        else:
            _send(cid)
        return True
    page = _area_h() - 60
    step = {"UP": 60, "DOWN": -60, "PGUP": page, "PGDN": -page, "HOME": 1 << 20, "END": -(1 << 20)}.get(k)
    if step:
        S["scroll"] = max(0, S["scroll"] + step)        # the upper end is known when drawing
        return True
    text = _edit(k, DRAFTS.get(cid, ""))
    if text is None or S["ask"] is not None or M.can_write(cid):
        return False
    DRAFTS[cid] = text[:400]
    KB.shift = False
    return True


def _key_new(k):
    n = S["new"]
    if k in ("ENTER", "ESC"):
        return _new_key("DONE" if k == "ENTER" else "CLOSE")
    if n["busy"]:
        return False
    if k == "TAB":
        n["private"] = not n["private"]
        return True
    text = _edit(k, n["name"])
    if text is None:
        return False
    n["name"] = text[:40]
    KB.shift = False
    return True


def _key_contacts(k):
    found = _found()
    n = _choose(k, S["c_sel"], len(found), _c_rows())
    if n is not None:
        S.update(c_sel=n, c_page=n // _c_rows())
        return True
    if k == "ENTER":
        n = S["c_sel"] if S["c_sel"] is not None else 0 if S["query"] else None
        if n is not None and n < len(found):
            S.update(contact=found[n]["key"], searching=False, sure=None)
            return "full"
        return False
    if k == "ESC":
        if not S["query"] and not S["searching"]:
            return False
        S.update(query="", searching=False, c_page=0, c_sel=None)
        return True
    text = _edit(k, S["query"])
    if text is None:
        return False
    S.update(query=text[:30], c_page=0, c_sel=None)
    return True


def _key_contact(k):
    c = app.M.contacts.get(S["contact"])
    if k == "ESC" or c is None:
        S.update(contact=None, sure=None)
        return "full"
    if k == "ENTER" and c["type"] in mesh.NO_DM:
        return _manage()
    if k == "ENTER":
        open_chat("d-" + c["key"])
        S.update(contact=None, keep=True)
        return "goto", "chats"
    return False


# ---------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------
FILTERS = (("All", None), ("Favourites", mesh.FAV), ("Chats", P.CHAT), ("Repeaters", P.REPEATER), ("Rooms", P.ROOM), ("Sensors", P.SENSOR))


def _c_rows(typing=None):
    typing = S["searching"] if typing is None else typing
    if PORTRAIT:
        return ((KB_Y - 74 if typing else SIDE[0][1]) - 6 - C_Y) // C_ROW
    return ((KB_Y - 4 if typing else NAV_Y - 2) - C_Y) // C_ROW


def _c_side():
    """Buttons Up and Down; upright they are above the keyboard while searching"""
    return _row(KB_Y - 74) if PORTRAIT and S["searching"] else SIDE


def _filters():
    return FILTER_BOXES


def _found():
    return app.M.contact_list(FILTERS[S["c_type"]][1], S["query"])


def _contacts(d, cfg):
    M = app.M
    for i, box in enumerate(_filters()):
        _button(d, ("filter", i), box, FILTERS[i][0], active=i == S["c_type"])
        yield
    label = shown(S["query"]) if S["query"] else "Search"
    _button(d, "search", C_SEARCH, fit(d, label, "small", 180), active=S["searching"] or bool(S["query"]))
    found = _found()
    rows = _c_rows()
    n = _c_rows(True)
    yield from _foot(d, S["searching"], C_Y + n * C_ROW,
                     lambda k: (k[1] < n if k[0] == "c" else k[0] == "filter") if isinstance(k, tuple) else k == "search" or not PORTRAIT and k in ("up", "down", "page", "count"))
    if S["searching"]:
        yield from _keyboard(d)
    last = _pages(len(found), rows, "c_page")
    _side(d, S["c_page"], last, _c_side(), str(len(found)) + (", full" if M.full else ""))
    if not S["searching"]:
        _button(d, "c_add", C_ADD, "+ Contact", off=not M.online or scanner.camera is None)
        _button(d, "c_me", C_ME, "My QR", off=not M.info.get("key"))
    yield
    for i in range(rows):
        y = C_Y + i * C_ROW
        n = S["c_page"] * rows + i
        if n >= len(found):
            text = ""
            if i == 0:
                text = "No favourites yet: open a contact, then Favourite" if S["c_type"] == 1 and M.contacts and not S["query"] else "Nothing found" if M.contacts else shown(M.text) if not M.online else "No contacts on the node"
            if _new(("c", i), text):
                d.clear_rect(16, y, LIST_W + 8, C_ROW)
                put(d, text, 40, y + 20, disp.FG_DIM)
                yield
            continue
        c = found[n]
        sig = (c["key"], c["name"], c["type"], _route(c["hops"]), _age(c["seen"]), n == S["c_sel"], M.is_fav(c))
        bg = SELECTED if sig[5] else CARD
        if not _new(("c", i), sig):
            continue
        d.rect(16, y, LIST_W, C_ROW - 6, bg, fill=True)
        yield
        dy = 9 if PORTRAIT else 19                      # upright: two lines
        if sig[6]:
            _star(d, 51, y + dy + 14)
        put(d, fit(d, shown(c["name"]) or c["key"][:12], "small", 530), 70 if sig[6] else 40, y + dy, disp.FG, "small", bg)
        x, dy = (40, 45) if PORTRAIT else (640, dy)
        put(d, P.TYPES.get(c["type"], "?"), x, y + dy, disp.UP if c["type"] == P.CHAT else disp.FG_DIM, "small", bg)
        yield
        put(d, sig[3], x + 150, y + dy, disp.FG_DIM, "small", bg)
        draw_right(d, sig[4], 16 + LIST_W - 20, y + dy, disp.FG_DIM, "small", bg)
        yield


def _touch_contacts(x, y):
    if S["searching"] and y >= KB_Y:
        key = KB.touch(x, y, KB_Y)
        if key in ("DONE", "CLOSE"):
            S["searching"] = False
            if key == "CLOSE":
                S["query"] = ""
            return True
        if key:
            S["query"] = KB.apply(key, S["query"])[:30]
            S["c_page"] = 0
        return True
    for i, box in enumerate(_filters()):
        if gfx.hit(box, x, y, 4):
            S.update(c_type=i, c_page=0)
            return True
    if gfx.hit(C_SEARCH, x, y, 4):
        if S["query"] and not S["searching"]:           # second tap: search off
            S.update(query="", c_page=0)
            return True
        S.update(searching=True, c_page=0)
        KB.reset("Done", shift=False)
        return True
    side = _c_side()
    if x >= LIST_END or y >= side[0][1] - 4 and PORTRAIT:
        for i, step in ((0, -1), (1, 1)):
            if gfx.hit(side[i], x, y, 6):
                S["c_page"] += step
                _pages(len(_found()), _c_rows(), "c_page")
                return True
        if S["searching"]:
            return False
        if gfx.hit(C_ADD, x, y, 4) and app.M.online and scanner.camera:
            start_scan("contact")
            return "full"
        if gfx.hit(C_ME, x, y, 4) and app.M.info.get("key"):
            S["share"] = "me"
            return "full"
        return False
    i = (y - C_Y) // C_ROW
    found = _found()
    n = S["c_page"] * _c_rows() + i
    if y >= C_Y and i < _c_rows() and n < len(found):
        S.update(contact=found[n]["key"], searching=False, sure=None)
        return "full"
    return False



def _sure(what):
    """First tap asks, the second one within 5 s does it."""
    s = S["sure"]
    if s and s[0] == what and hal.ticks_diff(hal.ticks_ms(), s[1]) < CONFIRM_MS:
        S["sure"] = None
        return True
    S["sure"] = (what, hal.ticks_ms())
    _refresh(CONFIRM_MS + 50)
    return False


def _asks(what):
    s = S["sure"]
    return bool(s and s[0] == what and hal.ticks_diff(hal.ticks_ms(), s[1]) < CONFIRM_MS)


def _via(key):
    """Names of the repeaters on the way to a contact; ? = several repeaters have this start of the key"""
    return " > ".join([(shown(c["name"]) or h) + ("" if sure else "?") if c else h for h, c, sure in app.M.way(key)])


def _points(key):
    """Positions on the way from the own node to a contact, None = position not known"""
    M = app.M
    c = M.contacts.get(key)
    if c is None or c["hops"] is None:
        return []
    return [M.info.get("pos")] + [x and x.get("pos") for _h, x, _s in M.way(key)] + [c.get("pos")]


def _contact_actions(c):
    """[(action, label, active, off, colour)] for the boxes ACTIONS"""
    M = app.M
    online, kind = M.online, c["type"]
    out = [("manage", "Manage", True, False, None)] if kind in mesh.NO_DM else [("message", "Message", True, False, None)]
    if kind == P.ROOM:
        out.append(("manage", "Manage" if M.repeaters.session(c["key"])["role"] else "Log in", False, False, None))
    return out + [("favourite", "Favourite", M.is_fav(c), not online, None), ("values", "Values", False, not online, None),
                  ("map", "On the map", False, len([p for p in _points(c["key"]) if p]) < 2 and not c.get("pos"), None),
                  ("path", "Reset route", False, c["hops"] is None or not online, None),
                  ("delete", "Really delete?" if _asks("contact") else "Delete", False, not online, disp.ALERT_RED if online else None)]


def _contact(d, cfg):
    M = app.M
    c = M.contacts.get(S["contact"])
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, W - 190, (shown(c["name"]) or c["key"][:12]) if c else "Contact deleted", disp.ACCENT)
    yield
    if c:
        rows = (("Type", P.TYPES.get(c["type"], "?")), ("Route", _route(c["hops"])),
                ("Last advert", _age(c["seen"]) + (" ago" if c["seen"] and _age(c["seen"]) != "now" else "")), ("Via", _via(c["key"]) or "-"), ("Public key", c["key"][:32]), ("", c["key"][32:]))
        for i, (k, v) in enumerate(rows):
            _line(d, ("kv", i), 40, TOP + 100 + i * 44, CT_X - 40 if PORTRAIT else 1000, k, disp.FG_DIM)
            _line(d, ("v", i), CT_X, TOP + 100 + i * 44, CT_W, v)
            yield
        for i, (_op, label, active, off, color) in enumerate(_contact_actions(c)):
            _button(d, ("a", i), ACTIONS[i], label, active=active, off=off, color=color)
            yield
    t = _toast()
    _line(d, "toast", 40, CT_TOAST, W - 80 if PORTRAIT else 1000, t[0] if t else "", disp.UP if t and t[1] else disp.AMBER)


def _touch_contact(x, y):
    M = app.M
    c = M.contacts.get(S["contact"])
    if gfx.hit(BACK, x, y, 6):
        S.update(contact=None, sure=None)
        return "full"
    if c is None:
        return False
    for i, (op, _label, _active, off, _color) in enumerate(_contact_actions(c)):
        if not gfx.hit(ACTIONS[i], x, y, 4):
            continue
        if off:
            return False
        if op == "manage":
            return _manage()
        if op == "message":
            open_chat("d-" + c["key"], typing=True)
            S.update(contact=None, keep=True)
            return ("goto", "chats")
        if op == "values":
            return _open_values()
        if op == "map":
            _show_way(c["key"])
            return ("goto", "map")
        if op == "favourite":
            _run(M.set_favourite(c["key"], not M.is_fav(c)))
        elif op == "path":
            _run(M.reset_path(c["key"]))
        elif _sure("contact"):
            _run(M.remove_contact(c["key"]))
        return True
    return False


# ---------------------------------------------------------------------
# Measured values of a contact (telemetry), asked for by radio
# ---------------------------------------------------------------------
V_ROWS = 12
FRESH_S = 60                                # so new values are not asked for again when the page is opened


def _ask_values():
    M, key = app.M, S["contact"]
    if M.online and not any([s["busy"] for s in M.repeaters.sessions.values()]):
        app.JOBS.append(M.repeaters.telemetry(key))


def _open_values():
    S.update(tele=True, toast=None, sure=None)
    s = app.M.repeaters.session(S["contact"])
    if not s["busy"]:
        s.update(text="", ok=True)
    if int(ntp_clock.unix_time()) - s["tele_at"] > FRESH_S:
        _ask_values()
    return "full"


def _value(v):
    return shown(v.replace(" \u00b0C", " C"))           # the font has no degree sign


def _channel(name, ch):
    return name + (" ({})".format(ch) if ch > 1 else "")


def _values(d, cfg):
    M = app.M
    c = M.contacts.get(S["contact"])
    s = M.repeaters.session(S["contact"])
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, R_TITLE, shown(c["name"]) or c["key"][:12] if c else "Contact deleted", disp.ACCENT)
    _button(d, "v_ask", R_TABS[1][2], "Ask", active=M.online and not s["busy"], off=not M.online or bool(s["busy"]))
    yield
    rows = [(_channel(n, ch), _value(v)) for n, v, ch in s["tele"] or ()][:V_ROWS - 1]
    if s["tele"] is not None:
        rows.append(("As of", _when(s["tele_at"], cfg)))
    for i in range(V_ROWS):
        x, y = (40, TOP + 84 + i * 44) if PORTRAIT else (40 + i // 6 * 620, TOP + 84 + i % 6 * 44)
        k, v = rows[i] if i < len(rows) else ("No values yet" if not rows and i == 0 else "", "")
        _line(d, ("v_k", i), x, y, 220, k, disp.FG_DIM)
        _line(d, ("v_v", i), x + 226, y, 384, v)
        yield
    text, color = _rep_state(s) if M.online else (shown(M.text), disp.AMBER)
    _para(d, "v_t", 40, TOP + 640 if PORTRAIT else 490, text, color)


def _touch_values(x, y):
    if gfx.hit(BACK, x, y, 6):
        S["tele"] = False
        return "full"
    if gfx.hit(R_TABS[1][2], x, y, 4):
        _ask_values()
        return True
    return False


def _key_values(k):
    if k == "ESC":
        S["tele"] = False
        return "full"
    if k == "ENTER":
        _ask_values()
        return True
    return False


# ---------------------------------------------------------------------
# Node
# ---------------------------------------------------------------------
NODE_BUTTONS = (("advert", "Advert near"), ("flood", "Advert all"), ("trace", "Trace"), ("rescan", "Reload"), ("reconnect", "Reconnect"),
                ("reboot", "Restart node"))


def _node_boxes():
    return NODE_BOXES


def _node(d, cfg):
    M = app.M
    i = M.info
    bat = "{:.2f} V, {} %".format(*M.battery) if M.battery and M.battery[1] is not None else "-"
    left = (("Status", shown(M.text) if M.state != "lost" else "Not reachable"), ("Address", app.node_address(cfg) or "web UI, page Node"),
            ("Name", shown(i.get("name", "-"))), ("Model", shown(i.get("model", "-"))),
            ("Firmware", i.get("firmware", "-")), ("Battery", bat), ("WiFi", shown(M.wifi.get("ssid", "-"))))
    radio = "{:g} MHz, {:g} kHz, SF{}, CR{}".format(i["freq"], i["bw"], i["sf"], i["cr"]) if i.get("freq") else "-"
    right = (("Radio", radio), ("TX power", "{} of {} dBm".format(i["tx_power"], i["max_tx_power"]) if "tx_power" in i else "-"),
             ("Region", shown(M.scope) or "none"), ("Contacts", "{} of {}{}".format(len(M.contacts), i.get("max_contacts") or "?", " - full" if M.full else "")),
             ("Channels", "{} of {}".format(len(M.channels), i.get("max_channels") or "?")),
             ("Unread", str(M.unread()[0])), ("Saving", shown(M.store.error) or "ok"))
    col = {"online": disp.UP, "lost": disp.ALERT_RED, "displaced": disp.ALERT_RED}.get(M.state, disp.AMBER)
    for k in range(7):
        for side, (label, value) in ((0, left[k]), (1, right[k])):
            x, y = (40, TOP + 20 + (k + 7 * side) * 40) if PORTRAIT else (40 + 640 * side, TOP + 20 + k * 40)
            _line(d, ("k", side, k), x, y, 150, label, disp.FG_DIM)
            _line(d, ("v", side, k), x + 150, y, 490 if PORTRAIT else 420, value, col if (side, k) == (0, 0) else disp.FG)
            yield
    t = _toast()
    lines = [(x[1], _when(x[0], cfg)) for x in M.notes[-2:]]
    if M.state in ("lost", "displaced"):
        lines = [(M.text, "")] + lines
    y0 = TOP + (610 if PORTRAIT else 312)
    if t and not PORTRAIT:                      # the result of an action takes the place of the second note
        lines = [lines[0] if lines else ("", ""), ("", "")]
    for k in range(1 if t and not PORTRAIT else 2):
        s = lines[k] if k < len(lines) else ("", "")
        _line(d, ("note", k), 40, y0 + k * 36, W - 80, shown(s[0]), disp.FG_DIM, right=s[1])
    if PORTRAIT:
        _line(d, "toast", 40, y0 + 88, W - 80, t[0] if t else "", disp.UP if t and t[1] else disp.AMBER)
    elif t:
        _line(d, ("note", 1), 40, y0 + 36, W - 80, t[0], disp.UP if t[1] else disp.AMBER)
    _button(d, "rad", NODE_RAD, "Radio", off=not M.online)
    _button(d, "con", NODE_CON, "Connection")
    _button(d, "set", NODE_SET, "Settings", active=M.online, off=not M.online)
    yield
    for k, box in enumerate(_node_boxes()):
        op, label = NODE_BUTTONS[k]
        if op == "reboot" and _asks("reboot"):
            label = "Really restart?"
        _button(d, ("b", k), box, label, off=not M.online and op != "reconnect", color=disp.ALERT_RED if op == "reboot" and M.online else None)
        yield


def _touch_node(x, y):
    M = app.M
    if gfx.hit(NODE_CON, x, y, 4):
        return _open_connection()
    if gfx.hit(NODE_RAD, x, y, 4):
        return _open_radio() if M.online else False
    if gfx.hit(NODE_SET, x, y, 4):
        return _open_settings() if M.online else False
    for k, box in enumerate(_node_boxes()):
        if gfx.hit(box, x, y, 4):
            op = NODE_BUTTONS[k][0]
            if op == "reconnect":
                M.reconnect()
                return True
            if not M.online:
                return False
            if op == "reboot":
                if _sure("reboot"):
                    _run(M.reboot())
            else:
                _run({"advert": lambda: M.advert(False), "flood": lambda: M.advert(True), "trace": M.trace, "rescan": M.rescan}[op]())
            return True
    return False


# ---------------------------------------------------------------------
# Radio of the node: statistics with their history, and the nodes in direct reach
# ---------------------------------------------------------------------
RAD_TABS = (("stats", "Statistics"), ("near", "Nearby"))
S_ROWS = 12


def _open_radio():
    S["rad"] = {"tab": "stats"}
    S.update(toast=None, sure=None)
    _read_radio()
    return "full"


def _read_radio():
    async def job():
        try:
            await app.M.read_stats()
        except LinkError:
            pass
    app.JOBS.append(job())


def _radio(d, cfg):
    M, tab = app.M, S["rad"]["tab"]
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, R_TITLE, "Radio", disp.ACCENT)
    for (t, label), (_t, _l, box) in zip(RAD_TABS, R_TABS):
        _button(d, ("n_tab", t), box, label, active=t == tab)
    yield
    if tab == "near":
        yield from _near(d, cfg)
        return
    rows = repeater.own_rows(M.stats) + [(_channel(n, ch), _value(v)) for n, v, ch in M.stats.get("tele") or ()]
    if not rows:
        rows = [("Not supported by this firmware" if M.online else shown(M.text), "")]
    for i in range(S_ROWS):
        x, y = (40, TOP + 80 + i * 36) if PORTRAIT else (40 + i // 6 * 620, TOP + 76 + i % 6 * 40)
        k, v = rows[i] if i < len(rows) else ("", "")
        _line(d, ("n_k", i), x, y, 226 if v else 580, k, disp.FG_DIM)
        if v or DRAWN.get(("n_v", i)):
            _line(d, ("n_v", i), x + 232, y, 370, v)
        yield
    for i, (name, unit) in enumerate((("Noise floor", "dBm"), ("Channel in use", "%"))):
        yield from _chart(d, ("chart", i), CHARTS[i], name, unit, i)


def _chart(d, key, box, name, unit, part):
    """History of the last 12 hours"""
    M = app.M
    x, y, w, h = box
    if not _new(key, (box, len(M.trend), M._slot)):
        return
    d.rect(x, y, w, h, CARD, fill=True)
    put(d, name + ", " + unit, x + 16, y + 8, disp.FG_DIM, "small", CARD)
    draw_right(d, "12 h", x + w - 16, y + 8, disp.FG_DIM, "small", CARD)
    yield
    vals = [t and t[part] for t in M.trend]
    known = [v for v in vals if v is not None]
    if len(known) < 2:
        put(d, "Collecting values ...", x + 16, y + h // 2, disp.FG_DIM, "small", CARD)
        return
    lo, hi = (0, max(1, max(known))) if part else (min(known), max(known))
    if hi - lo < 4 and not part:
        lo, hi = lo - 2, hi + 2
    x0, y0, cw, ch = x + 84, y + 48, w - 104, h - 72
    for v, yy in ((hi, y0), (lo, y0 + ch)):
        d.hline(x0, yy, cw, disp.FG_FAINT)
        draw_right(d, "{:g}".format(v), x0 - 10, yy - 14, disp.FG_DIM, "small", CARD)
    yield
    n, last = len(vals), None
    for i, v in enumerate(vals):
        p = None
        if v is not None:
            p = x0 + (mesh.TREND - n + i) * cw // mesh.TREND, y0 + ch - int((v - lo) * ch / (hi - lo))
            if last:
                d.line(last[0], last[1], p[0], p[1], disp.ACCENT)
                d.line(last[0], last[1] + 1, p[0], p[1] + 1, disp.ACCENT)
        last = p
        if i % 20 == 19:
            yield


def _near(d, cfg):
    M = app.M
    n, found = M.near, M.near_list()
    busy = n["busy"]
    _button(d, "n_find", CON_FIND, "Search", active=M.online and not busy, off=busy or not M.online)
    t = _toast()
    text = "Searching ... repeaters, rooms and sensors in direct reach" if busy else t[0] if t and not t[1] else \
        "{} in direct reach, {}".format(len(found), _when(n["at"], cfg)) if n["at"] else "Who hears this node directly?"
    x, y, w = (24, TOP + 84, W - 48) if PORTRAIT else (24, CON_FIND[1] + 14, CON_FIND[0] - 40)
    _line(d, "n_note", x, y, w, text, disp.FG_DIM)
    yield
    for i in range(NEAR_ROWS):
        p = found[i] if i < len(found) else None
        if not _new(("n_row", i), p):
            continue
        y = CON_Y + i * SET_ROW
        d.rect(16, y, W - 32, SET_ROW - 6, CARD if p else disp.BLACK, fill=True)
        if p:
            right = "{} dBm,  SNR {:g} here, {:g} there".format(p[4], p[3], p[5])
            rw = width(d, right) + 60
            put(d, fit(d, shown(p[1]), "small", W - 72 - rw), 40, y + 18, disp.FG, "small", CARD)
            draw_right(d, right, W - 40, y + 18, disp.FG_DIM, "small", CARD)
        yield


def _touch_radio(x, y):
    M, r = app.M, S["rad"]
    if gfx.hit(BACK, x, y, 6):
        S["rad"] = None
        return "full"
    for (t, _label), (_t, _l, box) in zip(RAD_TABS, R_TABS):
        if gfx.hit(box, x, y, 4):
            r["tab"] = t
            if t == "stats" and M.online:
                _read_radio()
            return "full"
    if r["tab"] != "near":
        return False
    if gfx.hit(CON_FIND, x, y, 4):
        if M.online and not M.near["busy"]:
            _run(M.discover())
            return True
        return False
    i, found = (y - CON_Y) // SET_ROW, M.near_list()
    if y < CON_Y or i >= min(len(found), NEAR_ROWS):
        return False
    if found[i][0] not in M.contacts:
        S["toast"] = ("This node is not in your contacts yet, its next advert brings its name", False, hal.ticks_add(hal.ticks_ms(), 6000))
        return True
    S.update(rad=None, contact=found[i][0], sure=None, tele=False, rep=None, scan=None, keep=True)
    return "goto", "contacts"


# ---------------------------------------------------------------------
# Connection to the node: network, USB or Bluetooth; search for nodes with Bluetooth and enter the PIN
# ---------------------------------------------------------------------
CON_NAMES = (("lan", "Network"), ("usb", "USB socket"), ("bt", "Bluetooth"))
CON_ROWS = 5


def _open_connection():
    S["con"] = {"nodes": [], "pick": None, "text": "", "busy": False, "note": None}
    S.update(toast=None, sure=None, set=None)
    return "full"


def _con_view():
    s = S["con"]
    return s and (s["pick"] and s["pick"]["addr"])


def _con_nodes():
    """The stored node first, then what was found."""
    n = app._node(app.CFG)
    out = list(S["con"]["nodes"])
    if n.get("bt_addr") and n["bt_addr"] not in [x["addr"] for x in out]:
        out.insert(0, {"addr": n["bt_addr"], "type": n["bt_type"], "name": n["bt_name"] or n["bt_addr"], "rssi": None})
    return out[:CON_ROWS]


def _con_store(change, text):
    """Saves the changed settings of the connection -> ok"""
    s = S["con"]
    try:
        msg = app.store({"node": dict(app._node(app.CFG), **change)})
    except ValueError as e:
        msg = str(e)
    s["note"] = (msg or text, not msg)
    return not msg


def _con_search():
    s = S["con"]
    s.update(busy=True, note=None)

    async def job():
        found, msg = await app.bt_scan()
        s.update(busy=False, nodes=found or [], note=(msg, False) if msg else None if found else ("No node found. One that is connected is not visible.", False))
        _refresh()
    app.JOBS.append(job())


def _con_note(d, x, y, w):
    s = S["con"]
    text, ok = ("Searching ...", None) if s["busy"] else s["note"] or (shown(app.M.text), app.M.online or None)
    _line(d, "c_note", x, y, w, text, disp.UP if ok else disp.FG_DIM if ok is None else disp.AMBER)


def _connection(d):
    s, n = S["con"], app._node(app.CFG)
    _button(d, "back", BACK, "Back")
    if s["pick"]:
        p = s["pick"]
        _line(d, "title", 160, TOP + 20, W - 190, shown(p["name"]), disp.ACCENT)
        yield
        _field(d, "c_f", N_FIELD, s["text"], "PIN, 6 digits")
        _button(d, "c_ok", N_CREATE, "Connect", active=True)
        yield
        _para(d, "c_h", 24, TOP + 146, "Empty: the stored PIN." if p["addr"] == n["bt_addr"] and n["bt_pin"] else "It is on the display of the node, or set in its settings.", disp.FG_DIM)
        _con_note(d, 24, TOP + (230 if PORTRAIT else 190), W - 48)
        yield
        yield from _keyboard(d)
        return
    _con_note(d, 160, TOP + 20, W - 176)
    for (via, label), box in zip(CON_NAMES, CON_KINDS):
        _button(d, ("c_k", via), box, label, active=n["via"] == via)
    _button(d, "c_find", CON_FIND, "Search Bluetooth", off=s["busy"])
    yield
    nodes = _con_nodes()
    for i in range(CON_ROWS):
        p = nodes[i] if i < len(nodes) else None
        right = "" if p is None else "{} dBm".format(p["rssi"]) if p["rssi"] is not None else "stored"
        if not _new(("c_row", i), p and (p["addr"], p["name"], right)):
            continue
        y = CON_Y + i * SET_ROW
        d.rect(16, y, W - 32, SET_ROW - 6, CARD if p else disp.BLACK, fill=True)
        if p:
            put(d, fit(d, shown(p["name"]), "small", W - 260), 40, y + 18, disp.FG, "small", CARD)
            draw_right(d, right, W - 40, y + 18, disp.FG_DIM, "small", CARD)
        yield


def _con_kind(via):
    n = app._node(app.CFG)
    if via == "lan" and not n["host"]:
        S["con"]["note"] = ("Enter the address in the web interface, page Node.", False)
    elif via == "bt" and not (n["bt_addr"] and n["bt_pin"]):
        _con_search()
    elif via != n["via"]:
        _con_store({"via": via}, "Saved")


def _con_connect():
    s = S["con"]
    p = s["pick"]
    if _con_store({"via": "bt", "bt_addr": p["addr"], "bt_type": p["type"], "bt_name": p["name"], "bt_pin": s["text"]}, "Saved"):
        app.M.reconnect()                                       # also with the same PIN: do not wait for the next try
        S["con"] = None                                         # the page Node shows how it goes on
        return "full"
    return True


def _con_edit(text):
    S["con"].update(text="".join([c for c in text if c in "0123456789"])[:6], note=None)


def _con_close():
    s = S["con"]
    if s["pick"]:
        s.update(pick=None, note=None)
    else:
        S["con"] = None
    return "full"


def _touch_connection(x, y):
    s = S["con"]
    if gfx.hit(BACK, x, y, 6):
        return _con_close()
    if s["pick"]:
        if y >= KB_Y:
            k = KB.touch(x, y, KB_Y)
            if k == "CLOSE":
                return _con_close()
            if k == "DONE":
                return _con_connect()
            if k:
                _con_edit(KB.apply(k, s["text"]))
            return True
        return _con_connect() if gfx.hit(N_CREATE, x, y, 6) else False
    if s["busy"]:
        return False
    for (via, _label), box in zip(CON_NAMES, CON_KINDS):
        if gfx.hit(box, x, y, 4):
            _con_kind(via)
            return True
    if gfx.hit(CON_FIND, x, y, 4):
        _con_search()
        return True
    i, nodes = (y - CON_Y) // SET_ROW, _con_nodes()
    if y < CON_Y or i >= len(nodes):
        return False
    s.update(pick=nodes[i], text="", note=None)
    KB.reset("Connect", shift=False)
    KB.signs = True
    return "full"


def _key_connection(k):
    s = S["con"]
    if k == "ESC":
        return _con_close()
    if not s["pick"]:
        return False
    if k == "ENTER":
        return _con_connect()
    text = _edit(k, s["text"])
    if text is None:
        return False
    _con_edit(text)
    return True


# ---------------------------------------------------------------------
# Settings of the node (node_settings.py): a list in four tabs, and a page for each setting
# ---------------------------------------------------------------------
def _open_settings():
    s = S["set"] = {"tab": 0, "key": None, "text": "", "busy": True, "note": None}
    S.update(toast=None, sure=None)

    async def job():
        try:
            await app.M.load_settings()
        except LinkError as e:
            s["note"] = (shown(str(e)), False)
        s["busy"] = False
        _refresh()
    app.JOBS.append(job())
    return "full"


def _open():
    """The setting that is open, None = the list"""
    for t in N.table(app.M) if S["set"] and S["set"]["key"] else ():
        if t[0] == S["set"]["key"]:
            return t
    return None


def _set_view():
    s = S["set"]
    return s and (s["tab"], s["key"])


def _set_note(d, x, y, w):
    """What is going on -> drawn as one line"""
    s, M = S["set"], app.M
    text, ok = ("Please wait ...", None) if s["busy"] else (shown(M.text), False) if not M.online else s["note"] or ("", None)
    _line(d, "s_note", x, y, w, text, disp.UP if ok else disp.FG_DIM if ok is None else disp.AMBER)


def _settings(d):
    s = S["set"]
    _button(d, "back", BACK, "Back")
    _set_note(d, 160, TOP + 20, W - 176 if PORTRAIT else SET_TABS[0][0] - 176)
    for i, box in enumerate(SET_TABS):
        _button(d, ("s_tab", i), box, N.GROUPS[i], active=s["tab"] == i)
    yield
    rows = [t for t in N.table(app.M) if t[1] == s["tab"]]
    for i in range(7):
        t = rows[i] if i < len(rows) else None
        text = "" if t is None else shown(N.label(t[0], t[5]))
        if not _new(("s_row", i), t and (t[0], text)):
            continue
        y = SET_Y + i * SET_ROW
        d.rect(16, y, W - 32, SET_ROW - 6, CARD if t else disp.BLACK, fill=True)
        if t:
            put(d, t[2], 40, y + 18, disp.FG_DIM, "small", CARD)
            yield
            draw_right(d, fit(d, text, "small", W // 2 - 60) if text else "****" if t[0] == "pin" else ">" if t[3] == "action" else "-", W - 40, y + 18, disp.FG, "small", CARD)
        yield


def _touch_settings(x, y):
    s = S["set"]
    if gfx.hit(BACK, x, y, 6):
        S["set"] = None
        return "full"
    for i, box in enumerate(SET_TABS):
        if gfx.hit(box, x, y, 4):
            s.update(tab=i, note=None)
            return "full"
    rows = [t for t in N.table(app.M) if t[1] == s["tab"]]
    i = (y - SET_Y) // SET_ROW
    if y < SET_Y or i >= len(rows) or s["busy"] or not app.M.online:
        return False
    t = rows[i]
    s.update(key=t[0], text=t[5] if t[3] in N.TYPED else "", note=None)
    S["sure"] = None
    KB.reset("Save", shift=False)
    KB.signs = t[3] == "num" or t[0] == "position"
    return "full"


def _set_options(key):
    """-> [(value, name, box)]"""
    out, w = [], (W - 32 + 10) // SET_COLS
    many = len(N.options(key)) > 12
    for i, (v, text) in enumerate(N.options(key)):
        h = 66 if many else 80
        out.append((v, text, (16 + i % SET_COLS * w, SET_Y + (96 if PORTRAIT else 56) + i // SET_COLS * h, w - 10, h - 10)))
    return out


def _setting(d):
    s = S["set"]
    key, _g, name, kind, hint, now = _open()
    ready = app.M.online and not s["busy"]
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, W - 190, name, disp.ACCENT)
    yield
    if kind in N.TYPED:
        _field(d, "s_f", N_FIELD, s["text"], "Empty")
        _button(d, "s_ok", N_CREATE, "Really?" if _asks("set") else "Save", active=ready, off=not ready)
        yield
        _para(d, "s_h", 24, TOP + 146, hint, disp.FG_DIM)
        _set_note(d, 24, TOP + (230 if PORTRAIT else 190), W - 48)
        yield
        yield from _keyboard(d)
        return
    _para(d, "s_h", 24, SET_Y + 6, hint, disp.FG_DIM)
    for v, text, box in _set_options(key):
        _button(d, ("s_o", v), box, "Really change?" if _asks(("set", v)) else text, active=v == now and kind != "action", off=not ready)
        yield
    y = max([b[1] + b[3] for _v, _t, b in _set_options(key)]) + 12
    _set_note(d, 24, y, W - 48)


def _set_save(v):
    """Writes the open setting; a risky one after a second tap."""
    s, M = S["set"], app.M
    t = _open()
    if s["busy"] or not M.online or t is None:
        return
    if v == t[5] and t[3] != "action":
        s["key"] = None
        return
    if t[0] in N.RISKY and not _sure("set" if t[3] in N.TYPED else ("set", v)):
        s["note"] = ("Wrong radio settings cut the node off from the others. Tap again to confirm.", False)
        return
    s.update(busy=True, note=None)

    async def job():
        ok, text = await N.change(M, t[0], v)
        s.update(busy=False, note=(shown(text), ok))
        if ok and s["key"] == t[0]:
            s["key"] = None                                     # back to the list
        _refresh()
    app.JOBS.append(job())


def _set_edit(text):
    s = S["set"]
    s.update(text=text[:40], note=None)
    S["sure"] = None


def _set_close():
    S["set"].update(key=None, note=None)
    S["sure"] = None
    return "full"


def _touch_setting(x, y):
    s = S["set"]
    if gfx.hit(BACK, x, y, 6):
        return _set_close()
    t = _open()
    if t[3] not in N.TYPED:
        for v, _text, box in _set_options(t[0]):
            if gfx.hit(box, x, y, 4):
                _set_save(v)
                return True
        return False
    if y >= KB_Y:
        k = KB.touch(x, y, KB_Y)
        if k == "CLOSE":
            return _set_close()
        if k == "DONE":
            _set_save(s["text"])
        elif k:
            text = KB.apply(k, s["text"])
            if text != s["text"]:
                _set_edit(text)
        return True
    if gfx.hit(N_CREATE, x, y, 6):
        _set_save(s["text"])
        return True
    return False


def _key_setting(k):
    s, t = S["set"], _open()
    if t is None:
        if k == "ESC":
            S["set"] = None
            return "full"
        if k == "TAB":
            s.update(tab=(s["tab"] + 1) % len(N.GROUPS), note=None)
            return "full"
        return False
    if k == "ESC":
        return _set_close()
    if t[3] not in N.TYPED:
        return False
    if k == "ENTER":
        _set_save(s["text"])
        return True
    text = _edit(k, s["text"])
    if text is None:
        return False
    _set_edit(text)
    KB.shift = False
    return True


# ---------------------------------------------------------------------
# Managing a repeater by radio (repeater.py): login, status, console
# ---------------------------------------------------------------------
# the second button depends on the type: neighbours of a repeater, messages of a room, values of a sensor
R_SECOND = {P.ROOM: ("chat", "Messages"), P.SENSOR: ("values", "Values")}
R_BUTTONS = (("status", "Get status"), ("neighbors", "Neighbours"), ("advert", "Advert"), ("clock sync", "Set clock"), ("reboot", "Restart"),
             ("logout", "Log out"))
R_LINE = 30


def _manage():
    s = app.M.repeaters.session(S["contact"])
    S["rep"] = {"tab": "status", "text": "", "typing": not s["role"]}
    S["toast"] = None
    KB.reset("Log in" if not s["role"] else "Send", shift=False)
    return "full"


def _rep_view():
    r = S["rep"]
    return r and (r["tab"], bool(app.M.repeaters.session(S["contact"])["role"]))


def _rep_state(s):
    """-> (text, colour) of the line that says what is going on"""
    t = _toast()
    if t:
        return t[0], disp.AMBER
    if s["busy"]:
        return "Waiting for the answer by radio ...", disp.FG_DIM
    return shown(s["text"]), disp.UP if s["ok"] else disp.AMBER


def _repeater(d, cfg):
    M, r = app.M, S["rep"]
    c = M.contacts.get(S["contact"])
    _button(d, "back", BACK, "Back")
    _line(d, "title", 160, TOP + 20, R_TITLE, (shown(c["name"]) or c["key"][:12]) if c else "Contact deleted", disp.ACCENT)
    yield
    if c is None:
        return
    s = M.repeaters.session(c["key"])
    busy = bool(s["busy"]) or not M.online
    text, color = _rep_state(s) if M.online else (shown(M.text), disp.AMBER)
    if not s["role"]:
        n = r["text"]
        _field(d, "r_pw", N_FIELD, "*" * (len(n) - 1) + n[-1:], "Password")
        _button(d, "r_ok", N_CREATE, "Log in", active=not busy, off=busy)
        yield
        for i, t in enumerate(("Password of the room, or of its administrator. It is not stored." if c["type"] == P.ROOM else
                               "Password of the administrator, or of a guest who may only see the status. It is not stored.",
                               "Logged in here before? Then leave it empty, this node is remembered there.")):
            _para(d, ("r_h", i), 24, TOP + 146 + i * (84 if PORTRAIT else 36), t, disp.FG_DIM)
        _para(d, "r_t", 24, TOP + (324 if PORTRAIT else 240), text, color)
        yield
        yield from _keyboard(d)
        return
    admin = s["role"] == "admin"
    for tab, label, box in R_TABS:
        _button(d, ("r_tab", tab), box, label, active=r["tab"] == tab, off=tab == "console" and not admin)
    yield
    if r["tab"] == "status":
        rows = M.repeaters.rows(c["key"])
        for i in range(12):
            x, y = (40, TOP + 84 + i * 44) if PORTRAIT else (40 + i // 6 * 620, TOP + 84 + i % 6 * 44)
            k, v = rows[i] if i < len(rows) else ("As of", _when(s["at"], cfg)) if rows else ("No status yet" if i == 0 else "", "")
            _line(d, ("r_k", i), x, y, 220, k, disp.FG_DIM)
            _line(d, ("r_v", i), x + 226, y, 384, v)
            yield
        _para(d, "r_t", 40, TOP + 640 if PORTRAIT else 490, text, color)
        for i, box in enumerate(_node_boxes()):
            op, label = _rep_button(i, c)
            if op == "reboot" and _asks("rep reboot"):
                label = "Really restart?"
            _button(d, ("r_b", i), box, label, off=op not in R_FREE and (busy or not admin and op != "status"),
                    color=disp.ALERT_RED if op == "reboot" and admin and not busy else None)
            yield
        return
    y = (KB_Y if r["typing"] else NAV_Y) - BTN_H - 6
    n = (y - 40 - AREA_Y) // R_LINE
    top = KB_Y - BTN_H - 46
    yield from _foot(d, r["typing"], AREA_Y + 4 + (top - AREA_Y) // R_LINE * R_LINE,
                     lambda k: k[1] < (top - AREA_Y) // R_LINE if k[0] == "r_l" else k in ("back", "title") or k[0] == "r_tab")
    _field(d, "r_cmd", (16, y, SIDE_X - 28, BTN_H), r["text"], "Command", r["typing"] or bool(usb_keyboard.STATE["device"]))
    ready = bool(r["text"].strip()) and not busy
    _button(d, "r_send", (SIDE_X, y, SIDE_W, BTN_H), "Send", active=ready, off=not ready)
    yield
    if r["typing"]:
        yield from _keyboard(d)
    out = []
    for _ts, kind, t in reversed(s["log"]):                     # only as many as fit
        part = []
        for t in t.split("\n"):
            part += wrap(d, shown(t), "small", W - 90)
        out = [((kind + " " if kind != "<" and not i else "   ") + p, kind) for i, p in enumerate(part)] + out
        if len(out) >= n:
            break
        yield
    out = out[-n:] or [("Type a command, for example  ver  or  get radio", "!")]
    for i in range(n):
        t, kind = out[i] if i < len(out) else ("", "<")
        _line(d, ("r_l", i), 24, AREA_Y + 4 + i * R_LINE, W - 48, t, {">": disp.ACCENT, "!": disp.FG_DIM}.get(kind, disp.FG))
        yield
    _line(d, "r_t", 24, y - 32, W - 48, text, color)


R_FREE = ("logout", "chat", "values")           # buttons that are always available


def _rep_button(i, c):
    return R_SECOND.get(c["type"], R_BUTTONS[1]) if i == 1 else R_BUTTONS[i]


def _rep_send():
    """Log in or send the command, whatever the page is showing."""
    M, r, key = app.M, S["rep"], S["contact"]
    R = M.repeaters
    s = R.session(key)
    if s["busy"] or not M.online:
        return
    S["toast"] = None
    text = r["text"]
    if not s["role"]:
        async def login():
            if (await R.login(key, text))[0]:
                if S["rep"] is r:                               # still on this page
                    r.update(text="", typing=False)
                    KB.reset("Send", shift=False)
                await R.status(key)
        app.JOBS.append(login())
    elif text.strip():
        if repeater.risky(text) and not _sure("rep " + text):
            S["toast"] = ("This can cut off the device. Send again to confirm.", False, hal.ticks_add(hal.ticks_ms(), CONFIRM_MS))
            return
        r["text"] = ""
        app.JOBS.append(R.command(key, text))


def _rep_close():
    S.update(rep=None, sure=None, toast=None)
    return "full"


def _rep_edit(text):
    r = S["rep"]
    r["text"] = text[:160 if app.M.repeaters.session(S["contact"])["role"] else repeater.MAX_PASSWORD]


def _touch_repeater(x, y):
    M, r, key = app.M, S["rep"], S["contact"]
    R = M.repeaters
    if gfx.hit(BACK, x, y, 6) or key not in M.contacts:
        return _rep_close()
    s = R.session(key)
    if not s["role"] or r["tab"] == "console" and r["typing"]:
        if y >= KB_Y:
            k = KB.touch(x, y, KB_Y)
            if k == "CLOSE":
                if not s["role"]:
                    return _rep_close()
                r["typing"] = False
                return True
            if k == "DONE":
                _rep_send()
            elif k:
                _rep_edit(KB.apply(k, r["text"]))
            return True
    if not s["role"]:
        if gfx.hit(N_CREATE, x, y, 6):
            _rep_send()
            return True
        return False
    for tab, _label, box in R_TABS:
        if gfx.hit(box, x, y, 4) and (tab == "status" or s["role"] == "admin"):
            r["tab"] = tab
            return "full"
    if r["tab"] == "console":
        fy = (KB_Y if r["typing"] else NAV_Y) - BTN_H - 6
        if gfx.hit((SIDE_X, fy, SIDE_W, BTN_H), x, y, 6):
            _rep_send()
            return True
        if gfx.hit((16, fy, SIDE_X - 28, BTN_H), x, y, 4) and not r["typing"]:
            r["typing"] = True
            KB.reset("Send", shift=False)
            return True
        return False
    for i, box in enumerate(_node_boxes()):
        if not gfx.hit(box, x, y, 4):
            continue
        op = _rep_button(i, M.contacts[key])[0]
        if op == "chat":
            open_chat("d-" + key)
            S.update(contact=None, rep=None, sure=None, toast=None, keep=True)
            return "goto", "chats"
        if op == "values":
            S["rep"] = None
            return _open_values()
        if op == "logout":
            s.update(role="", text="")
            r.update(text="", typing=True)
            KB.reset("Log in", shift=False)
            return "full"
        if s["busy"] or not M.online or op != "status" and s["role"] != "admin":
            return False
        if op == "status":
            app.JOBS.append(R.status(key))
        elif op != "reboot" or _sure("rep reboot"):
            app.JOBS.append(R.command(key, op))
            if op == "neighbors":
                r.update(tab="console", typing=False)
                return "full"
        return True
    return False


def _key_repeater(k):
    r = S["rep"]
    role = app.M.repeaters.session(S["contact"])["role"]
    if k == "ESC":
        if role and r["typing"] and r["tab"] == "console":
            r["typing"] = False
            return True
        return _rep_close()
    if k == "TAB" and role == "admin":
        r["tab"] = "status" if r["tab"] == "console" else "console"
        return "full"
    if role and r["tab"] == "status":
        return False
    if k == "ENTER":
        _rep_send()
        return True
    text = _edit(k, r["text"])
    if text is None:
        return False
    _rep_edit(text)
    KB.shift = False
    return True


# ---------------------------------------------------------------------
# Map: own node and the contacts that have sent a position
# ---------------------------------------------------------------------
M_COLORS = {P.CHAT: 0x2E7D32, P.REPEATER: 0xC62828, P.ROOM: 0x6A1B9A, P.SENSOR: 0x00838F, 0: 0x1565C0}
M_MAX = 300                                     # markers, the latest heard first
VIEW = {"z": None, "x": 0, "y": 0, "sel": None}
_POS = {"key": None, "ver": 0, "n": 0, "list": []}
GERMANY = (51200000, 10400000)


def _positions():
    """[(public key, name, type (0 = own node), x, y)], the latest heard last, the own node at the end"""
    M = app.M
    k = (M.contacts_ver, len(M.contacts), M.info.get("pos"), M.info.get("name"))
    if _POS["key"] != k:
        out = [(c["key"], shown(c["name"]) or c["key"][:8], c["type"]) + tiles.project(*c["pos"]) for c in M.contact_list() if c.get("pos")]
        _POS["n"] = len(out)
        out = out[:M_MAX]
        out.reverse()
        if M.info.get("pos"):
            out.append((M.info["key"], shown(M.info["name"]), 0) + tiles.project(*M.info["pos"]))
        if sorted(out) != sorted(_POS["list"]):     # an advert alone must not draw the map again
            _POS["ver"] += 1
        _POS.update(key=k, list=out)
    return _POS["list"]


def _show_all():
    pts = _positions()
    if pts:
        VIEW["z"], VIEW["x"], VIEW["y"] = tiles.fit([p[3:] for p in pts], M_W - 200, M_H - 100)


def _show_me():
    pos = app.M.info.get("pos")
    if pos:
        VIEW["x"], VIEW["y"] = tiles.project(*pos)
        VIEW["z"] = max(VIEW["z"] or 0, 11)
    return bool(pos)


def _show_way(key):
    """The whole way from the own node to a contact, as large as possible"""
    pts = [tiles.project(*p) for p in _points(key) if p]
    pos = (app.M.contacts.get(key) or {}).get("pos")
    if not pts and pos:                         # no route yet: only the contact
        pts = [tiles.project(*pos)]
    if pts:
        VIEW["z"], VIEW["x"], VIEW["y"] = tiles.fit(pts, M_W - 200, M_H - 100)
    VIEW["sel"] = key


def _screen_xy(p):
    s = tiles.BITS - 8 - VIEW["z"]
    return (p[3] >> s) - (VIEW["x"] >> s) + M_W // 2, (p[4] >> s) - (VIEW["y"] >> s) + TOP + M_H // 2


def _zoom(step):
    z = max(tiles.MIN_ZOOM, min(tiles.MAX_ZOOM, VIEW["z"] + step))
    if z == VIEW["z"]:
        return False
    VIEW["z"] = z
    return True


def _map(d):
    pts = _positions()
    if VIEW["z"] is None and not _show_me():
        _show_all()
    z, cx, cy = VIEW["z"], VIEW["x"], VIEW["y"]
    if z is None:                               # nothing known yet: stays free for the first position
        z = 6
        cx, cy = tiles.project(*GERMANY)
        VIEW.update(x=cx, y=cy)
    for i, (key, label) in enumerate((("+", "+"), ("-", "-"), ("me", "Me"), ("all", "All"), ("open", "Contact"))):
        off = (z >= tiles.MAX_ZOOM, z <= tiles.MIN_ZOOM, not app.M.info.get("pos"), not pts, VIEW["sel"] not in app.M.contacts)[i]
        _button(d, ("m", key), M_BTN[i], label, off=off)
    yield
    # Tiles: the middle of the map first
    s = tiles.BITS - 8 - z
    left, top = (cx >> s) - M_W // 2, (cy >> s) - M_H // 2
    n = 1 << z
    grid = [(abs(tx * 256 + 128 - left - M_W // 2) + abs(ty * 256 + 128 - top - M_H // 2), tx, ty)
            for ty in range(top >> 8, (top + M_H - 1 >> 8) + 1) for tx in range(left >> 8, (left + M_W - 1 >> 8) + 1)]
    grid.sort()
    tiles.want([(z, tx, ty) for _d, tx, ty in grid if 0 <= tx < n and 0 <= ty < n])
    way = _points(VIEW["sel"]) if VIEW["sel"] else []
    marks = (z, cx, cy, VIEW["sel"], _POS["ver"], way)
    if DRAWN.get("marks") not in (None, marks):  # old markers are on the tiles
        for k in [k for k in DRAWN if isinstance(k, tuple) and k[0] == "t"]:
            del DRAWN[k]
        DRAWN["marks"] = None
    for _d, tx, ty in grid:
        png = tiles.get((z, tx, ty)) if 0 <= tx < n and 0 <= ty < n else b""
        if not _new(("t", tx, ty), (z, left, top, bool(png))):
            continue
        DRAWN["marks"] = None                   # the markers have to be drawn again on top
        x, y = tx * 256 - left, ty * 256 - top
        ox, oy = max(0, -x), max(0, -y)
        x, y = x + ox, y + oy
        w, h = min(256 - ox, M_W - x), min(256 - oy, M_H - y)
        if png:
            d.target.drawPng(png, x, TOP + y, w, h, ox, oy)
        else:
            d.rect(x, TOP + y, w, h, CARD, fill=True)
        yield
    if DRAWN.get("marks") != marks:
        DRAWN["marks"] = "part"
        yield from _way_lines(d, way)
        yield from _markers(d, pts)
        DRAWN["marks"] = marks
    yield
    source = tiles.SOURCE.format(ntp_clock.local_time({})[0][0])
    if PORTRAIT:
        _line(d, "m_info", 16, TOP + M_H + 6, W - 32, _map_info())
        _line(d, "m_source", 16, TOP + M_H + 40, W - 32, "" if VIEW["sel"] else _own_place(), right=source)
    else:
        _line(d, "m_info", 16, NAV_Y - 36, M_W - 16, _map_info(), right=source)


def _clip(x0, y0, x1, y1):
    """The part of a line that is inside the map, None = outside"""
    left, right, top, bottom = 2, M_W - 3, TOP + 2, TOP + M_H - 3
    a, b = 0.0, 1.0
    for p, q in ((x0 - x1, x0 - left), (x1 - x0, right - x0), (y0 - y1, y0 - top), (y1 - y0, bottom - y0)):
        if p == 0:
            if q < 0:
                return None
        elif p < 0:
            a = max(a, q / p)
        else:
            b = min(b, q / p)
    if a > b:
        return None
    return int(x0 + a * (x1 - x0)), int(y0 + a * (y1 - y0)), int(x0 + b * (x1 - x0)), int(y0 + b * (y1 - y0))


def _way_lines(d, way):
    """Line over the repeaters; yellow where a repeater without a known position is left out"""
    last, gap = None, False
    for p in way:
        if p is None:
            gap = True
            continue
        here = _screen_xy((None, None, None) + tiles.project(*p))
        if last:
            line = _clip(last[0], last[1], here[0], here[1])
            if line:
                for k in (-1, 0, 1, 2):
                    if abs(line[2] - line[0]) > abs(line[3] - line[1]):
                        d.target.drawLine(line[0], line[1] + k, line[2], line[3] + k, 0xE69500 if gap else 0x1565C0)
                    else:
                        d.target.drawLine(line[0] + k, line[1], line[2] + k, line[3], 0xE69500 if gap else 0x1565C0)
                yield
        last, gap = here, False


def _markers(d, pts):
    taken = []                                  # places of the names, so that they do not cover each other
    sel = None
    todo = []
    for p in pts:
        x, y = _screen_xy(p)
        if not (12 <= x < M_W - 12 and TOP + 12 <= y < TOP + M_H - 12):
            continue
        if p[0] == VIEW["sel"]:
            sel = (p, x, y)
            continue
        todo.append((p, x, y))
    if sel:
        todo.append(sel)
    for p, x, y in todo:
        r = 12 if p[2] == 0 or sel and p is sel[0] else 9
        d.target.fillCircle(x, y, r + 3, 0xFFFFFF)
        d.target.fillCircle(x, y, r, M_COLORS.get(p[2], 0x555555))
        yield
    for p, x, y in reversed(todo):              # selected and own node first, then the latest heard
        name = fit(d, p[1], "tiny", 220)
        w, h = width(d, name, "tiny"), d.line_height("tiny")
        bx = x + 18 if x + 22 + w < M_W else x - 18 - w
        by = max(TOP, min(TOP + M_H - h, y - h // 2))
        if bx < 0 or any([bx < a + c + 6 and a < bx + w + 6 and by < b + h and b < by + h for a, b, c in taken]):
            continue
        taken.append((bx, by, w))
        put(d, name, bx, by, disp.FG, "tiny", disp.BLACK)
        yield


def _map_info():
    M = app.M
    if VIEW["sel"]:
        c = M.contacts.get(VIEW["sel"])
        if c:
            via = _via(c["key"])
            parts = [shown(c["name"]) or c["key"][:12], P.TYPES.get(c["type"], "?"), _route(c["hops"]) + (" via " + via if via else ""), _age(c["seen"])]
            if M.info.get("pos") and c.get("pos"):
                dist = tiles.km(M.info["pos"], c["pos"])
                parts.append("{:.1f} km".format(dist) if dist < 20 else "{} km".format(int(dist + 0.5)))
            return ",  ".join(parts)
        if VIEW["sel"] == M.info.get("key"):
            return ",  ".join([x for x in (shown(M.info["name"]), "this node", _own_place()) if x])
    if tiles.STATE["error"]:
        return "Map not loaded: " + tiles.STATE["error"]
    n = _POS["n"]
    text = "{} of {} contacts have sent a position".format(n, len(M.contacts)) if n else "No contact has sent a position yet"
    own = "" if PORTRAIT else _own_place()      # upright it has a line of its own
    return "{} of {} contacts with position,  {}".format(n, len(M.contacts), own) if own else text


def _own_place():
    """Where the own position on the map comes from"""
    M = app.M
    if not M.online:
        return ""
    return {"fix": "own position by GPS", "search": "GPS is searching"}.get(M.gps) or ("" if M.info.get("pos") else "own position unknown")


def _touch_map(x, y):
    for i, box in enumerate(M_BTN):
        if gfx.hit(box, x, y, 4):
            if i < 2:
                VIEW["z"] = VIEW["z"] or 6
                return _zoom(1 - 2 * i)
            if i == 2:
                return _show_me()
            if i == 3:
                _show_all()
                return True
            return _map_contact()
    if x >= M_W or y >= TOP + M_H:
        return False
    if VIEW["z"] is None:
        VIEW["z"] = 6
    best = None
    for p in _positions():
        px, py = _screen_xy(p)
        far = (px - x) * (px - x) + (py - y) * (py - y)
        if far <= 34 * 34 and (best is None or far <= best[0]):
            best = far, p[0]
    if best:
        VIEW["sel"] = best[1]
        return True
    return _move(x - M_W // 2, y - TOP - M_H // 2)      # the touched place becomes the middle


def _move(dx, dy):
    s, top = tiles.BITS - 8 - VIEW["z"], (1 << tiles.BITS) - 1
    VIEW["x"] = max(0, min(top, VIEW["x"] + (dx << s)))
    VIEW["y"] = max(0, min(top, VIEW["y"] + (dy << s)))
    return True


def _map_contact():
    if VIEW["sel"] not in app.M.contacts:
        return False
    _close_chat()
    S.update(contact=VIEW["sel"], sure=None, scan=None, rep=None, tele=False, keep=True)
    return "goto", "contacts"


def _key_map(k):
    if k in ("+", "-", "PGUP", "PGDN", "LEFT", "RIGHT", "UP", "DOWN"):
        VIEW["z"] = VIEW["z"] or 6
    if k in ("+", "-", "PGUP", "PGDN"):
        return _zoom(1 if k in ("+", "PGUP") else -1)
    if k == "ENTER":
        return _map_contact()
    if k == "ESC":
        r, VIEW["sel"] = VIEW["sel"] is not None, None
        return r
    if k == "HOME":
        return _show_me()
    step = {"LEFT": (-300, 0), "RIGHT": (300, 0), "UP": (0, -200), "DOWN": (0, 200)}.get(k)
    return _move(*step) if step else False


arrange(False)
