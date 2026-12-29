"""
Settings of the node that can be changed, one table for the display and the browser. Only what the firmware of the node knows is offered.

table(m) -> settings with their present values; change(m, key, value) -> (ok, text), writes one of them and reads the node again.
The node keeps some settings in one command (radio, "other parameters"): it is asked for the present values just before, so that
a change made with the phone app in the meantime is not undone.
Numbers are written and read as text and calculated with integers: the floats of MicroPython are too short for a position.
"""

import mesh_proto as P
import ntp_clock
from mesh_link import LinkError

GROUPS = ("Node", "Radio", "Network", "Contacts")
ONOFF = ((0, "Off"), (1, "On"))
WHO = ((0, "Nobody"), (1, "Selected contacts"), (2, "All contacts"))
ADD_BITS = {"overwrite": 1, "add_chat": 2, "add_repeater": 4, "add_room": 8, "add_sensor": 16}

# Suggested by the community, list of the MeshCore app (December 2026): name, kHz, Hz, SF, CR. Equal ones are together in one entry.
PRESETS = (("EU/UK (Narrow)", 869618, 62500, 8, 8), ("Czechia (Narrow)", 869432, 62500, 7, 5), ("HU, NL, SK", 869618, 62500, 7, 5), ("Portugal 868", 869618, 62500, 7, 6),
           ("Portugal 433", 433375, 62500, 9, 6), ("EU 433 (Narrow)", 433650, 62500, 8, 8), ("EU 433 (Long Range)", 433650, 250000, 11, 5),
           ("EU/UK (old)", 869525, 250000, 11, 5), ("USA, Canada", 910525, 62500, 7, 5), ("Southern California", 927875, 62500, 7, 5),
           ("Costa Rica", 910525, 125000, 11, 5), ("Brazil, AU: SA, WA", 923125, 62500, 8, 8), ("Australia: QLD", 923125, 62500, 8, 5), ("Australia", 915800, 250000, 10, 5),
           ("Australia (Narrow)", 916575, 62500, 7, 7), ("Australia (Mid)", 915075, 125000, 9, 5), ("New Zealand", 917375, 62500, 7, 5),
           ("NZ (Gisborne)", 917375, 250000, 11, 5), ("Thailand", 921000, 62500, 7, 5), ("Vietnam", 920250, 62500, 8, 5))
BANDWIDTHS = (7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000)

T_RADIO = "All nodes and repeaters you want to reach need the same radio settings."
T_ADD = "Shall the node add devices of this type by itself?"
T_TELE = "Which contacts are selected is set in the MeshCore app."
# key, group, name, kind (text | num = typed, pick = one of the options, action), hint
TABLE = (
    ("name", 0, "Name", "text", "Others see this name. At most 31 characters, umlauts count twice."),
    ("position", 0, "Position", "text", "Latitude, longitude, for example 52.5200, 13.4050. Empty = no position."),
    ("share_pos", 0, "Position in adverts", "pick", "Everybody who receives an advert can see the position."),
    ("pos_msg", 0, "Position in messages", "pick", "Added to the text of what you write. In a channel or a room everybody there can read it."),
    ("gps", 0, "GPS receiver", "pick", "The receiver of the node, needs more power. Then the position comes from the satellites."),
    ("pin", 0, "Bluetooth PIN", "num", "6 digits, for pairing with the phone app. 0 = chosen by the node. Counts after a restart of the node."),
    ("clock", 0, "Clock of the node", "action", "Sets the clock of the node to the time of the Tab5."),
    ("preset", 1, "Preset", "pick", T_RADIO),
    ("freq", 1, "Frequency (MHz)", "num", T_RADIO),
    ("bw", 1, "Bandwidth", "pick", T_RADIO),
    ("sf", 1, "Spreading factor", "pick", T_RADIO),
    ("cr", 1, "Coding rate", "pick", T_RADIO),
    ("tx_power", 1, "TX power (dBm)", "num", "Mind what is permitted in your country, antenna included."),
    ("repeat", 1, "Pass on messages", "pick", "The node works as a repeater too. The firmware allows this only at 433.000, 869.495 or 918.000 MHz."),
    ("scope", 2, "Region", "text", "Region for messages to the whole network, for example de. Empty = none."),
    ("path_hash", 2, "Path entry per repeater", "pick", "Longer entries tell repeaters apart better, but allow fewer hops. Old repeaters only know 1 byte."),
    ("acks", 2, "Extra confirmations", "pick", "Confirms direct messages more than once, for bad connections."),
    ("tele_base", 2, "Telemetry: battery", "pick", T_TELE),
    ("tele_loc", 2, "Telemetry: position", "pick", T_TELE),
    ("tele_env", 2, "Telemetry: sensors", "pick", T_TELE),
    ("auto_add", 3, "Add new contacts", "pick", "Which devices the node adds by itself when it hears their advert."),
    ("add_chat", 3, "Add chat devices", "pick", T_ADD),
    ("add_repeater", 3, "Add repeaters", "pick", T_ADD),
    ("add_room", 3, "Add rooms", "pick", T_ADD),
    ("add_sensor", 3, "Add sensors", "pick", T_ADD),
    ("max_hops", 3, "Distance of new contacts", "pick", "Devices further away are not added."),
    ("overwrite", 3, "Replace old contacts", "pick", "If the list is full, the oldest contact that is no favourite makes room."),
)
OPTIONS = {
    "preset": tuple(["{},{},{},{}".format(*p[1:]), p[0]] for p in PRESETS),
    "bw": tuple([b, P.decimal(b, 3).rstrip("0").rstrip(".") + " kHz"] for b in BANDWIDTHS),
    "sf": tuple([n, "SF" + str(n)] for n in range(5, 13)),
    "cr": tuple([n, "CR" + str(n)] for n in range(5, 9)),
    "path_hash": ((0, "1 byte"), (1, "2 bytes"), (2, "3 bytes")),
    "auto_add": ((0, "All"), (1, "Selected types")),
    "max_hops": ((0, "Any"), (1, "Direct only"), (2, "1 hop")) + tuple([n + 1, "{} hops".format(n)] for n in (2, 3, 4, 5, 6, 8, 10)),
    "pos_msg": ((0, "Off"), (1, "Direct messages"), (2, "All messages")),
    "clock": ((1, "Set clock"),),
    "tele_base": WHO, "tele_loc": WHO, "tele_env": WHO,
}
RISKY = ("preset", "freq", "bw", "sf", "cr")            # a wrong value cuts the node off from the mesh: asks before
TYPED = ("text", "num")


def options(key):
    return OPTIONS.get(key, ONOFF)


def value(m, key):
    """Present value, None = the firmware of the node does not know this setting (or not read yet)"""
    i, x = m.info, m.extra
    r = i.get("radio")
    if key == "name":
        return i.get("name")
    if key == "scope":
        return m.scope if m.has_scope else None
    if key == "position":
        return "{}, {}".format(P.decimal(i["pos"][0], 6), P.decimal(i["pos"][1], 6)) if i.get("pos") else "" if i else None
    if key == "pos_msg":                                    # kept on the Tab5, the node does not know it
        return m.pos_msg if i else None
    if key in ("share_pos", "acks"):
        v = i.get(key)
        return None if v is None else 1 if v else 0
    if key in ("path_hash", "repeat"):
        return i.get(key)
    if key == "gps":
        v = x.get("vars", {}).get("gps")
        return None if v is None else 0 if v == "0" else 1
    if key in ("pin", "clock"):
        return "" if i else None
    if key == "tx_power":
        return str(i["tx_power"]) if "tx_power" in i else None
    if key in RISKY:
        if not r:
            return None
        return "{},{},{},{}".format(*r) if key == "preset" else P.decimal(r[0], 3) if key == "freq" else r[("bw", "sf", "cr").index(key) + 1]
    if key[:5] == "tele_":
        return i["telemetry"] >> {"base": 0, "loc": 2, "env": 4}[key[5:]] & 3 if "telemetry" in i else None
    if "add" not in x:
        return None
    if key == "auto_add":
        return i.get("manual", 0) & 1
    return x["add"][1] if key == "max_hops" else 1 if x["add"][0] & ADD_BITS[key] else 0


def label(key, v):
    """Value as text for the display"""
    for o, text in () if key == "clock" else options(key):
        if o == v:
            return text
    return "own values" if key == "preset" else P.decimal(v, 3) + " kHz" if key == "bw" else "{} hops".format(v - 1) if key == "max_hops" else str(v)


def table(m):
    """-> [(key, group, name, kind, hint, value)]"""
    out = []
    for t in TABLE:
        v = value(m, t[0])
        if v is not None and (t[4] != T_ADD or m.info.get("manual", 0) & 1):       # the types only if not all are added anyway
            out.append(t + (v,))
    return out


def to_json(m):
    return {"groups": GROUPS, "settings": [{"key": k, "group": g, "name": n, "kind": kind, "hint": hint, "value": v, "risky": k in RISKY,
                                            "options": () if kind in TYPED else options(k)} for k, g, n, kind, hint, v in table(m)]}


# ---------------------------------------------------------------------
def _radio(key, v, now):
    """-> (kHz, Hz, SF, CR) with the new value; ValueError = no number"""
    r = list(now)
    if key == "preset":
        r = [int(x) for x in str(v).split(",")]
    elif key == "freq":
        r[0] = P.integer(str(v).replace(",", "."), 3)
    else:
        r[("bw", "sf", "cr").index(key) + 1] = int(v)
    if len(r) != 4 or not (150000 <= r[0] <= 2500000 and 7000 <= r[1] <= 500000 and 5 <= r[2] <= 12 and 5 <= r[3] <= 8):
        raise ValueError
    return r


def _position(v):
    if not v.strip():
        return 0, 0
    a, b = v.split(",")
    lat, lon = P.integer(a, 6), P.integer(b, 6)
    if abs(lat) > 90000000 or abs(lon) > 180000000:
        raise ValueError
    return lat, lon


WRONG = {"position": "The position must look like this: 52.5200, 13.4050", "freq": "The frequency must be between 150 and 2500 MHz",
         "pin": "The PIN must have 6 digits, or be 0", "tx_power": "TX power must be a number"}


async def change(m, key, v):
    if m.link is None or not m.online:
        return False, "not connected to the node"
    if key not in [t[0] for t in TABLE] or value(m, key) is None:
        return False, "not supported by this firmware"
    try:
        if key == "name":
            r = await m.set_name(str(v))
        elif key == "scope":
            r = await m.set_scope(str(v))
        elif key == "tx_power":
            r = await m.set_tx_power(int(v))
        else:
            r = await _change(m, key, v)
        if r[0] and key not in ("pin", "clock"):
            await m.load_settings()
    except (ValueError, TypeError):
        return False, WRONG.get(key, "This value is not possible")
    except LinkError as e:
        return False, str(e)
    return r


async def _change(m, key, v):
    ok = "Saved on the node"
    if key == "position":
        return await m._do(ok, P.set_position(*_position(str(v))))
    if key == "pin":
        text = str(v).strip()
        if text != "0" and not (len(text) == 6 and all("0" <= c <= "9" for c in text) and text[0] != "0"):
            raise ValueError
        return await m._do("Saved, counts after a restart of the node", P.set_pin(int(text)))
    if key == "clock":
        if not ntp_clock.is_synced():
            return False, "The Tab5 does not know the time yet"
        r = await m._do("Clock of the node set", P.set_time(int(ntp_clock.unix_time())))
        return r if r[0] or r[1] != P.ERRORS[6] else (False, "The clock of the node is ahead, it cannot be set back")
    if key in RISKY:
        _radio(key, v, m.info["radio"])                         # wrong input: do not ask the node first
    else:
        v = int(v)
        if v not in [o[0] for o in options(key)]:
            raise ValueError
    if key == "pos_msg":
        why = m.on_setting(v) if m.on_setting else ""
        m.pos_msg = m.pos_msg if why else v
        return not why, why or "Saved on the Tab5"
    if key == "gps":
        return await m._do(ok, P.set_var("gps", str(v)))
    if key == "path_hash":
        return await m._do(ok, P.set_path_hash(v))
    await m.load_settings()
    i = m.info
    if key in RISKY or key == "repeat":
        repeat = v if key == "repeat" else i.get("repeat") or 0
        r = await m._do(ok, P.set_radio(*(_radio(key, v, i["radio"]) if key != "repeat" else i["radio"]), repeat=repeat))
        return (False, "The node does not pass on messages at this frequency") if repeat and r[1] == P.ERRORS[6] else r
    if key in ("max_hops", "overwrite") or key[:4] == "add_":
        bits, hops = m.extra["add"]
        if key == "max_hops":
            hops = v
        else:
            bits = bits | ADD_BITS[key] if v else bits & ~ADD_BITS[key]
        return await m._do(ok, P.set_auto_add(bits, hops))
    manual, tele, share, acks = i["manual"], i["telemetry"], i["share_pos"], i["acks"]
    if key == "auto_add":
        manual = manual & ~1 | v
    elif key == "share_pos":
        share = v
    elif key == "acks":
        acks = v
    else:
        n = {"base": 0, "loc": 2, "env": 4}[key[5:]]
        tele = tele & ~(3 << n) | v << n
    return await m._do(ok, P.set_other(manual, tele, share, acks))
