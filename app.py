"""
Application Tab5 MeshCore: settings, messenger (mesh.py), API of the web interface.

Interface to the system (main, webserver, screens, config_store) as in Tab5 Home:
  DEFAULT_CONFIG, FREE_KEYS, SECRET_KEYS, PAGES, OPEN_GET, QUICK_LINKS, MAX_BODY, OPERATOR_POST, migrate(saved),
  boot_lines(cfg), setup(cfg, save_now), tasks(cfg), state(), status(), data(), bar_note(), alarm_counts(),
  validate(new_cfg), apply_config(cfg), to_config(cfg), route(...)

Rule: nothing blocks longer than ~20 ms at a time (one asyncio loop for display, web server and messenger).
"""

import asyncio

import ble_port
import config_store
import hal
import mesh
import mesh_proto
import mesh_store
import mesh_text
import node_settings
import qr
import repeater
import tiles
import usb_keyboard
import usb_port
from mesh_link import LinkError

DEFAULT_CONFIG = {
    "node": {"host": "", "port": 5000,      # MeshCore node with WiFi companion firmware; empty = off
             "via": "lan",                  # lan | usb = node with USB companion firmware at the USB-A socket | bt = Bluetooth
             "bt_addr": "", "bt_type": 0,   # node for Bluetooth: address, 0 public or 1 random
             "bt_name": "", "bt_pin": ""},
    "chat": {"beep_dm": True, "beep_mention": True, "beep_channel": False,
             "names": "",                   # further names that count as a mention, separated by commas
             "days": 90,                    # older messages are deleted
             "position": 0,                 # own position in messages: 0 no, 1 direct messages, 2 all
             "layout": "de"},               # keyboard on the display and at the USB socket: de | us
}
FREE_KEYS = ()
SECRET_KEYS = ("bt_pin",)
OPEN_GET = ()
ADMIN_GET = ("/api/repeater", "/api/node", "/api/radio", "/api/map")  # the console may show passwords, the others the position
OPERATOR_POST = ("/api/send", "/api/read", "/api/resend")
QUICK_LINKS = (("/api/mesh", "Messenger (JSON)"),)
MAX_BODY = {}
PAGE = 50                                   # messages or contacts per answer
MAP_PART, MAP_MAX = 100, 1000               # contacts in one answer of /api/map, and altogether
LAYOUTS = ("de", "us")

PAGES = [
    {"key": "CHAT", "path": "/", "aliases": ("/index.html",), "file": "chat.html", "assets": ("mesh.css", "chat.js", "share.js"),
     "title": "Messages", "sub": "Channels and direct messages", "menu_sub": "Channels and direct messages",
     "icon": '<path d="M5 5h14a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5h-8.5l-4.5 3.5v-3.5H5A1.5 1.5 0 0 1 3.5 15V6.5'
             'A1.5 1.5 0 0 1 5 5z"/><path d="M8 9.5h8M8 12.5h5"/>'},
    {"key": "CONTACTS", "path": "/contacts", "file": "contacts.html", "assets": ("mesh.css", "share.js"),
     "title": "Contacts", "sub": "Devices the node has heard", "menu_sub": "Devices the node has heard",
     "icon": '<circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19.5c.6-3.6 2.7-5.5 5.5-5.5s4.9 1.9 5.5 5.5"/>'
             '<path d="M15.5 5.6a3.2 3.2 0 0 1 0 5.8M17 14.4c2 .7 3.2 2.4 3.5 5.1"/>'},
    {"key": "MAP", "path": "/map", "file": "map.html", "assets": ("mesh.css", "map.js"),
     "title": "Map", "sub": "Own node, contacts and the way to them", "menu_sub": "Contacts with a position",
     "icon": '<path d="M9 4.5L3.5 6.5v13L9 17.5l6 2 5.5-2v-13L15 6.5z"/><path d="M9 4.5v13M15 6.5v13"/>'},
    {"key": "NODE", "path": "/node", "file": "node.html", "assets": ("mesh.css", "share.js"),
     "title": "Node", "sub": "Overview, channels and settings", "menu_sub": "Connection and channels",
     "icon": '<path d="M12 10v10.5M8.5 20.5h7"/><circle cx="12" cy="8" r="1.8"/><path d="M8 12a5.6 5.6 0 0 1 0-8M16 4a5.6 5.6 0 0 1 0 8'
             'M5.3 14.5a9.2 9.2 0 0 1 0-13M18.7 1.5a9.2 9.2 0 0 1 0 13"/>'},
]

CFG = None
M = None                        # mesh.Mesh
JOBS = []                       # coroutines from touches on the display, started by _jobs()
ON_CHANGE = []                  # f() after every change (app_screens)
_save_now = None


def migrate(saved):
    pass


def node_address(cfg):
    """Where the node is, "" = not set"""
    n = _node(cfg)
    if n.get("via") == "usb":
        return "USB socket"
    if n.get("via") == "bt":
        return "Bluetooth, {}".format(n.get("bt_name") or n["bt_addr"])
    return "{}:{}".format(n["host"], n["port"]) if n["host"] else ""


def boot_lines(cfg):
    where = node_address(cfg)
    return [("Node: {}".format(where) if where else "No node address set - web UI, page Node", None)]


def _node(cfg):
    return (cfg.get("app") or {}).get("node") or DEFAULT_CONFIG["node"]


def _chat(cfg):
    return (cfg.get("app") or {}).get("chat") or DEFAULT_CONFIG["chat"]


def _changed():
    for f in ON_CHANGE:
        f()


def _alert(kind):
    c = _chat(CFG)
    if c.get("beep_" + kind) or (c.get("beep_channel") and kind == "mention"):
        hal.beep(1800 if kind == "channel" else 2400, 160)


def setup(cfg, save_now):
    global CFG, M, _save_now
    CFG = cfg
    _save_now = save_now
    M = mesh.Mesh(config_store.path("messages.jsonl"))
    M.on_change = _changed
    M.on_alert = _alert
    M.on_setting = lambda v: store({"chat": {"position": v}})
    _configure()


def _configure():
    n, c = _node(CFG), _chat(CFG)
    via = n.get("via")
    host, port = (mesh.USB, 0) if via == "usb" else (mesh.BT, (n["bt_type"], n["bt_addr"], n["bt_pin"])) if via == "bt" else (n["host"], n["port"])
    M.configure(host, port, [x for x in c["names"].split(",") if x.strip()], c["days"], c.get("position", 0))


async def _jobs():
    while True:
        await hal.sleep_ms(30)
        while JOBS:
            asyncio.create_task(JOBS.pop(0))


def tasks(cfg):
    return [M.run(), M.keep(), _jobs(), usb_keyboard.task(), tiles.task()]


# ---------------------------------------------------------------------
# State for web interface, API, display
# ---------------------------------------------------------------------
def alarm_counts():
    return 0, 0


def bar_note():
    """Status bar of the display: number of unread messages."""
    n = M.unread()[0] if M else 0
    return "{} new".format(n) if n else ""


def state():
    """(kind, text) for the header (web) and the clock page (display); kind = ok | warn | bad | info."""
    s = M.state if M else "off"
    if s == "online":
        if M.store.error:
            return "warn", "Messages could not be saved"
        n = M.unread()[0]
        return "ok", ("{} unread message{}".format(n, "" if n == 1 else "s") if n else "No new messages")
    if s in ("connecting", "loading"):
        return "info", "Connecting to the node"
    if s == "displaced":
        return "bad", "Another network client is using the node"
    if s == "lost":
        return "bad", "Node not reachable"
    return "info", "No node address set"


def status():
    kind, text = state()
    if text.endswith(("unread message", "unread messages")):
        text = "New messages"                       # without the number: the browser translates fixed texts
    return {"state": {"kind": kind, "text": text}}


def data():
    """Open read API (/api/data, no login): only the state, no messages, names or settings."""
    s = M.state if M else "off"
    return {"state": {"kind": state()[0], "text": s}}


# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------
def check_node(n, old=None):
    """old: settings so far; they provide what is missing about Bluetooth, above all the PIN, which no browser gets to see"""
    if not isinstance(n, dict):
        raise ValueError("node: object expected")
    host, port = str(n.get("host") or "").strip(), n.get("port", 5000)
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0]
    if host.count(":") == 1:
        host, port = host.split(":")
    if len(host) > 80 or any(not (c.isalpha() or c.isdigit() or c in ".-_") or ord(c) > 127 for c in host):
        raise ValueError("The address is not valid")
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("The port must be between 1 and 65535")
    via = n.get("via", "lan")
    if via not in ("lan", "usb", "bt"):
        raise ValueError("node: via must be lan, usb or bt")
    out = {"host": host, "port": port, "via": via}
    out.update(_check_bt(n, old or {}))
    if via == "bt" and not (out["bt_addr"] and out["bt_pin"]):
        raise ValueError("Search for the node first and enter its PIN" if not out["bt_addr"] else "The PIN of the node has 6 digits")
    return out


def _check_bt(n, old):
    old = {k: old.get(k, v) for k, v in DEFAULT_CONFIG["node"].items() if k.startswith("bt_")}
    addr = str(n.get("bt_addr", old["bt_addr"]) or "").upper()
    parts = addr.split(":")
    if addr and (len(parts) != 6 or any([len(p) != 2 or any([c not in "0123456789ABCDEF" for c in p]) for p in parts])):
        raise ValueError("The Bluetooth address is not valid")
    same = addr == old["bt_addr"]
    kind = n.get("bt_type", old["bt_type"] if same else 0)
    if kind not in (0, 1):
        raise ValueError("The Bluetooth address is not valid")
    pin = str(n.get("bt_pin") or "").strip() or (old["bt_pin"] if same else "")
    if pin and (len(pin) != 6 or any([c not in "0123456789" for c in pin])):
        raise ValueError("The PIN of the node has 6 digits")
    return {"bt_addr": addr, "bt_type": int(kind), "bt_name": mesh_text.clean(str(n.get("bt_name", old["bt_name"] if same else "") or ""))[:48], "bt_pin": pin}


def _settings_json():
    """For the browser: without the PIN."""
    n = dict(_node(CFG))
    n["bt_pin_set"] = bool(n.pop("bt_pin", ""))
    return {"node": n, "chat": _chat(CFG), "usb": usb_port.supported(), "bt": ble_port.supported()}


async def bt_scan():
    """-> (list of nodes, "") or (None, reason)"""
    try:
        found = await ble_port.scan()
    except ble_port.BleError as e:
        return None, str(e)
    for n in found:
        n["name"] = mesh_text.clean(mesh_text.decode(n["name"])) or n["addr"]
    return found, ""


def check_chat(c, old):
    if not isinstance(c, dict):
        raise ValueError("chat: object expected")
    out = dict(old)
    for k in ("beep_dm", "beep_mention", "beep_channel"):
        if k in c:
            out[k] = bool(c[k])
    if "names" in c:
        out["names"] = ", ".join([x.strip()[:32] for x in str(c["names"] or "").split(",") if x.strip()][:8])
    if "days" in c:
        d = c["days"]
        if not isinstance(d, int) or isinstance(d, bool) or not 1 <= d <= 365:
            raise ValueError("Messages can be kept for 1 to 365 days")
        out["days"] = d
    if "position" in c:
        if c["position"] not in (0, 1, 2) or isinstance(c["position"], bool):
            raise ValueError("position: 0, 1 or 2 expected")
        out["position"] = c["position"]
    if "layout" in c:
        if c["layout"] not in LAYOUTS:
            raise ValueError("unknown keyboard")
        out["layout"] = c["layout"]
    return out


def validate(new_cfg):
    a = new_cfg.get("app")
    if not isinstance(a, dict):
        return
    if "node" in a:
        a["node"] = check_node(a["node"], _node(CFG or {}))
    if "chat" in a:
        a["chat"] = check_chat(a["chat"], _chat(CFG or {}))


def apply_config(cfg):
    global CFG
    CFG = cfg
    _configure()


def to_config(cfg):
    pass


# ---------------------------------------------------------------------
# API (after the login check of the web server)
# ---------------------------------------------------------------------
def _chat_json(cid):
    c = M.store.chats.get(cid) or {}
    msgs = c.get("msgs") or ()
    out = {"id": cid, "name": M.chat_name(cid), "dm": mesh_store.is_dm(cid), "fav": M.is_fav(M.contact_of(cid)), "unread": c.get("unread", 0),
           "mention": bool(c.get("mention"))}
    if msgs:
        m = msgs[-1]
        out["last"] = {"ts": m["ts"], "own": m["own"], "text": mesh_proto.cut(m["text"], 80), "status": m["status"]}
    return out


def _degrees(pos):
    """Millionths of a degree -> [latitude, longitude] or None"""
    return pos and [pos[0] / 1000000, pos[1] / 1000000]


def _node_json():
    i = M.info
    return {"state": M.state, "text": M.text, "battery": M.battery, "scope": M.scope, "wifi": M.wifi, "contacts": len(M.contacts), "full": M.full,
            "info": {k: i.get(k) for k in ("name", "key", "firmware", "build", "model", "version", "tx_power", "max_tx_power", "freq", "bw",
                                           "sf", "cr", "max_contacts", "max_channels")},
            "channels": [{"slot": s, "name": M.channels[s]["name"], "id": M.channels[s]["chat"],
                          "public": M.channels[s]["key"] == mesh_proto.PUBLIC_KEY} for s in sorted(M.channels)],
            "notes": M.notes[-10:], "store_error": M.store.error}


async def _node_action(d):
    """POST /api/node {"op": ...} -> (ok, text)"""
    op = d.get("op")
    if op == "advert":
        return await M.advert(bool(d.get("flood")))
    if op == "trace":
        return await M.trace()
    if op == "rescan":
        return await M.rescan()
    if op == "reconnect":
        M.reconnect()
        return True, "Connecting again"
    if op == "reboot":
        return await M.reboot()
    if op == "setting":
        return await node_settings.change(M, str(d.get("key") or ""), d.get("value"))
    if op == "name":
        return await M.set_name(str(d.get("name") or ""))
    if op == "scope":
        return await M.set_scope(str(d.get("name") or ""))
    if op == "tx_power":
        try:
            return await M.set_tx_power(int(d.get("dbm")))
        except (TypeError, ValueError):
            return False, "TX power must be a number"
    if op == "cli":
        return await M.cli(str(d.get("command") or ""))
    if op == "channel_add":
        return await M.create_channel(str(d.get("name") or ""), str(d.get("key") or ""), bool(d.get("private")))
    if op in ("channel_delete", "channel_key"):
        slot = d.get("slot")
        c = M.channels.get(slot) if isinstance(slot, int) else None
        if c is None or c["chat"] != d.get("id"):           # the list in the browser may be out of date
            return False, "The channel does not exist any more"
        return (True, mesh_proto.hexs(c["key"])) if op == "channel_key" else await M.delete_channel(slot)
    if op == "contact_add":
        try:
            kind, name, key = mesh_proto.parse_link(str(d.get("link") or ""))
        except ValueError as e:
            return False, str(e)
        return await M.add_contact(kind, name, mesh_proto.hexs(key)) if kind else (False, "This is a channel, not a contact")
    if op in ("contact_delete", "contact_path"):
        key = str(d.get("key") or "")
        if key not in M.contacts:
            return False, "not found on the node"
        return await (M.remove_contact(key) if op == "contact_delete" else M.reset_path(key))
    if op == "rep_logout":                                  # only forgotten here, the repeater keeps the node in its list
        key = str(d.get("key") or "")
        if M.repeaters.managed(key):
            M.repeaters.session(key).update(role="", text="")
        return True, ""
    if op == "favourite":
        key = str(d.get("key") or "")
        return await M.set_favourite(key, bool(d.get("on"))) if key in M.contacts else (False, "not found on the node")
    if op == "near":                                        # takes some seconds, the browser asks for the result with GET /api/radio
        if M.near["busy"] or not M.online:
            return False, "The search is already running" if M.near["busy"] else "not connected to the node"
        JOBS.append(M.discover())
        return True, ""
    if op in ("rep_login", "rep_status", "rep_cli", "values"):        # the answer comes by radio, the browser asks for it with GET /api/repeater
        key, R = str(d.get("key") or ""), M.repeaters
        if not (R.managed(key) or op == "values" and key in M.contacts):
            return False, "This contact has no login"
        if any([x["busy"] for x in R.sessions.values()]):
            return False, "Please wait for the last answer"
        JOBS.append(R.login(key, str(d.get("password") or "")) if op == "rep_login" else R.status(key) if op == "rep_status" else R.telemetry(key) if op == "values"
                    else R.command(key, str(d.get("command") or "")))
        return True, "Please wait ..."
    if op == "chat_delete":
        cid = str(d.get("id") or "")
        if not mesh_store.is_dm(cid) or cid not in M.store.chats:
            return False, "The conversation does not exist any more"
        return M.delete_chat(cid)
    return False, "unknown action"


def _unquote(s):
    parts = s.replace("+", " ").encode().split(b"%")
    out = parts[0]
    for p in parts[1:]:
        try:
            out += bytes((int(p[:2], 16),)) + p[2:]
        except ValueError:
            out += b"%" + p
    return mesh_text.decode(out)


def _num(q, key):
    try:
        return max(0, int(q.get(key) or 0))
    except ValueError:
        return 0


async def route(method, route, q, body, writer, headers):
    import webserver as ws            # own module, only a name lookup
    if method == "GET":
        if route == "/api/mesh":
            await ws.json_response(writer, {"ver": M.ver, "node": _node_json(), "chats": [_chat_json(c) for c in M.chat_list()]})
        elif route == "/api/chat":
            cid, before = q.get("id") or "", _num(q, "before")
            msgs = [m for m in (M.store.chats.get(cid) or {}).get("msgs", ()) if not before or m["id"] < before]
            await ws.json_response(writer, {"id": cid, "name": M.chat_name(cid), "blocked": M.can_write(cid), "max": M.max_bytes(cid), "place": bool(M.place(cid)),
                                            "more": len(msgs) > PAGE, "messages": msgs[-PAGE:]})
        elif route == "/api/contacts":
            kind, start = mesh.FAV if q.get("type") == mesh.FAV else _num(q, "type"), _num(q, "from")
            found = M.contact_list(kind or None, _unquote(q.get("q") or ""))
            await ws.json_response(writer, {"total": len(found), "all": len(M.contacts), "ver": M.contacts_ver, "full": M.full,
                                            "contacts": found[start:start + PAGE]})
        elif route == "/api/repeater":
            key = q.get("key") or ""
            if key not in M.contacts:
                await ws.json_response(writer, {"ok": False, "msg": "not found on the node"}, status=404)
                return True
            s = M.repeaters.session(key)
            await ws.json_response(writer, {"name": M.contacts[key]["name"], "flags": M.contacts[key]["flags"], "pos": bool(M.contacts[key].get("pos")), "seen": M.contacts[key]["seen"], "type": M.contacts[key]["type"], "login": M.repeaters.managed(key), "tele": s["tele"],
                                            "tele_at": s["tele_at"], "way": [(h, c and c["name"], sure) for h, c, sure in M.way(key)], "hops": M.contacts[key]["hops"], "role": s["role"], "busy": s["busy"], "ok": s["ok"], "msg": s["text"], "at": s["at"],
                                            "status": M.repeaters.rows(key), "log": s["log"]})
        elif route == "/api/map":                           # positions in degrees; in parts, so that nothing takes long
            if q.get("way"):
                await ws.json_response(writer, {"way": [(h, c and c["name"], sure) for h, c, sure in M.way(q["way"])],
                                                "points": [_degrees(p) for p in M.way_points(q["way"])]})
                return True
            found, start = [c for c in M.contact_list() if c.get("pos")], _num(q, "from")
            await ws.json_response(writer, {"ver": M.contacts_ver, "all": len(M.contacts), "total": min(len(found), MAP_MAX),
                                            "me": {"key": M.info.get("key"), "name": M.info.get("name"), "pos": _degrees(M.info.get("pos")), "gps": M.gps},
                                            "contacts": [[c["key"], c["name"], c["type"]] + _degrees(c["pos"]) + [c["seen"], c["hops"], M.is_fav(c)]
                                                         for c in found[start:min(start + MAP_PART, MAP_MAX)]]})
        elif route == "/api/radio":                         # statistics, history and the nodes in reach
            n = M.near
            await ws.json_response(writer, {"online": M.online, "at": M.stats.get("at", 0), "rows": repeater.own_rows(M.stats), "tele": M.stats.get("tele") or [],
                                            "trend": M.trend, "every": mesh.STATS_S, "near": {"busy": n["busy"], "at": n["at"], "list": M.near_list()}})
        elif route == "/api/node":                          # settings of the node, read now
            try:
                if M.online:
                    await M.load_settings()
                ok, msg = M.online, M.text
            except LinkError as e:
                ok, msg = False, str(e)
            await ws.json_response(writer, dict(node_settings.to_json(M), ok=True) if ok else {"ok": False, "msg": msg})
        elif route == "/api/app":
            await ws.json_response(writer, _settings_json())
        else:
            return False
        return True
    if method != "POST" or route not in ("/api/app", "/api/send", "/api/read", "/api/resend", "/api/node"):
        return False
    d = ws.json_body(body)
    if route == "/api/app":
        await _save(d, writer, ws)
        return True
    cid = str(d.get("id") or "")
    if route == "/api/node" and d.get("op") == "bt_scan":
        found, msg = await bt_scan()
        await ws.json_response(writer, {"ok": False, "msg": msg} if found is None else {"ok": True, "nodes": found})
        return True
    if route == "/api/node" and d.get("op") == "channel_share":
        await _share(M.chat_name(cid), M.channel_link(cid), "The channel does not exist any more", writer, ws)
        return True
    if route == "/api/node" and d.get("op") == "contact_share":
        await _share(M.info.get("name") or "", M.own_link(), "not connected to the node", writer, ws)
        return True
    if route == "/api/send":
        r = await M.send(cid, str(d.get("text") or ""))
    elif route == "/api/resend":
        r = await M.resend(cid, d.get("msg"))
    elif route == "/api/read":
        if d.get("all"):
            M.read_all()
        else:
            M.read(cid)
        r = True, ""
    else:
        r = await _node_action(d)
    # Answers of the node and keys must reach the browser unchanged: "msg" is translated there, "text" is not
    raw = r[0] and d.get("op") in ("cli", "channel_key")
    out = {"ok": r[0], "text" if raw else "msg": r[1]}
    if r[0] and d.get("op") == "channel_add":
        out["id"] = M.created
    await ws.json_response(writer, out)
    return True


async def _share(name, link, missing, writer, ws):
    """Link of a channel (with its key) or of the own contact and the QR code, one string of 0 and 1 per row."""
    if not link:
        await ws.json_response(writer, {"ok": False, "msg": missing})
        return
    g = qr.matrix(link.encode())
    while True:
        try:
            next(g)
        except StopIteration as e:
            rows = e.value
            break
        await hal.sleep_ms(0)
    await ws.json_response(writer, {"ok": True, "name": name, "text": link, "qr": ["".join([chr(48 + b) for b in r]) for r in rows]})


def store(new):
    """Checks and saves {"node": ..., "chat": ...}, from the browser or the display. -> "" or the reason; ValueError if not valid"""
    new = {"app": {k: new[k] for k in ("node", "chat") if k in new}}
    validate(new)
    a = CFG.setdefault("app", {})
    old = dict(a)
    a.update(new["app"])
    try:
        _save_now()
    except OSError as e:                # flash full: do not accept what would be gone after a restart
        a.clear()
        a.update(old)
        return "could not be saved ({})".format(e)
    _configure()
    _changed()
    return ""


async def _save(d, writer, ws):
    try:
        msg = store(d)
    except ValueError as e:
        await ws.json_response(writer, {"ok": False, "msg": str(e)}, status=400)
        return
    if msg:
        await ws.json_response(writer, {"ok": False, "msg": msg}, status=500)
        return
    await ws.json_response(writer, dict(_settings_json(), ok=True))
