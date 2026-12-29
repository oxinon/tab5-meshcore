"""
MeshCore companion protocol: building commands and reading answers. No connection, no state.

Over TCP a frame is  "<" + length (2 bytes) + data  to the node and  ">" + length + data  back, little endian.
The first byte of the data is the command or answer code. Codes from 0x80 come without being asked.
Source: companion firmware and the Python library "meshcore" (used by the chat on the PC).
"""

import hashlib
import struct
from binascii import hexlify, unhexlify

from mesh_text import clean, decode

try:
    import cryptolib
except ImportError:                 # firmware without it: repeated channel messages are not recognised
    cryptolib = None

MAX_FRAME = 300
MAX_TEXT = 160                  # bytes, not characters (firmware MAX_TEXT_LEN)
MAX_CLI = 170
CLI_MIN_VERSION = 14            # protocol version of firmware 1.18

# answers
OK, ERR, CONTACTS_START, CONTACT, CONTACTS_END, SELF_INFO, MSG_SENT = 0, 1, 2, 3, 4, 5, 6
DM, CHANNEL_MSG, CURR_TIME, NO_MORE, BATTERY, DEVICE_INFO = 7, 8, 9, 10, 12, 13
DM_V3, CHANNEL_MSG_V3, CHANNEL_INFO, CHANNEL_DATA, FLOOD_SCOPE, CLI_REPLY = 16, 17, 18, 27, 28, 29
CUSTOM_VARS, STATS, AUTO_ADD = 21, 24, 25
MESSAGES = (DM, CHANNEL_MSG, DM_V3, CHANNEL_MSG_V3)
# notifications
P_ADVERT, P_PATH, P_ACK, P_WAITING, P_TRACE, P_NEW_CONTACT, P_DELETED = 0x80, 0x81, 0x82, 0x83, 0x89, 0x8A, 0x8F
P_LOGIN_OK, P_LOGIN_FAIL, P_STATUS = 0x85, 0x86, 0x87         # answers of a repeater
P_TELEMETRY, P_CONTROL, P_FULL = 0x8B, 0x8E, 0x90              # measured values, answer to a search, contact list is full
P_RADIO = 0x88                                                # every packet the radio of the node receives, as it is
MAX_RADIO = 160                 # longest encrypted text that surely fits into P_RADIO (frames have 172 bytes in older firmware)

CHAT, REPEATER, ROOM, SENSOR = 1, 2, 3, 4
FAVOURITE = 1                   # lowest bit of the flags of a contact; the others are permissions
TYPES = {CHAT: "Chat", REPEATER: "Repeater", ROOM: "Room", SENSOR: "Sensor"}
ERRORS = {1: "not supported by this firmware", 2: "not found on the node", 3: "table of the node is full",
          4: "not possible right now", 5: "file error on the node", 6: "refused by the node (invalid value)"}

# The one world-wide "Public" channel has this fixed key. All other channels without a key of their own derive it
# from their name, so a channel that is merely called "Public" would reach nobody.
PUBLIC_KEY = b"\x8b\x33\x87\xe9\xc5\xcd\xea\x6a\xc9\xe5\xed\xba\xa1\x15\xcd\x72"


def hexs(b):
    return hexlify(b).decode()


def unhex(s):
    return unhexlify(s)


def frame(data):
    return b"<" + struct.pack("<H", len(data)) + data


def node_frame(data):
    """The same in the direction from the node."""
    return b">" + struct.pack("<H", len(data)) + data


class Parser:
    """Collects received bytes and returns complete frames."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        out = []
        buf = self.buf + data
        i, n = 0, len(buf)
        while True:
            if i < n and buf[i] != 0x3E:
                i = buf.find(b">", i)
                if i < 0:
                    i = n
            if n - i < 3:
                break
            size = buf[i + 1] | buf[i + 2] << 8
            if size == 0 or size > MAX_FRAME:                # not the start of a frame: search on
                i += 1
                continue
            if n - i < 3 + size:
                break
            out.append(buf[i + 3:i + 3 + size])
            i += 3 + size
        self.buf = buf[i:]
        return out


def _text(raw):
    """Text up to the first NUL."""
    raw = bytes(raw)
    i = raw.find(b"\0")
    return clean(decode(raw if i < 0 else raw[:i]))


def _u32(d, i):
    return struct.unpack("<I", d[i:i + 4])[0]


# ---------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------
APP_START = b"\x01\x03      tab5"
DEVICE_QUERY = b"\x16\x03"
GET_BATTERY = b"\x14"
GET_TIME = b"\x05"
GET_MSG = b"\x0a"
GET_SCOPE = b"\x40"
GET_VARS = b"\x28"
GET_AUTO_ADD = b"\x3b"
REBOOT = b"\x13reboot"
OWN_TELEMETRY = b"\x27\0\0\0"
CORE, AIR, PACKETS = 0, 1, 2      # parts of the statistics


def get_channel(idx):
    return bytes((31, idx))


def name_key(name):
    return hashlib.sha256(name.encode()).digest()[:16]


def set_channel(idx, name, key=None):
    """Without a key it is derived from the name; an empty name deletes the channel."""
    if key is None or name.startswith("#"):
        key = name_key(name)
    return bytes((32, idx)) + pad(name, 32) + key


def _quote(text):
    safe = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
    return "".join([chr(b) if b in safe else "%{:02X}".format(b) for b in text.encode()])


def channel_link(name, key):
    """Link for the QR code, as in docs/qr_codes.md of MeshCore."""
    return "meshcore://channel/add?name={}&secret={}".format(_quote(name), hexs(key))


def contact_link(name, key_hex, kind=CHAT):
    return "meshcore://contact/add?name={}&public_key={}&type={}".format(_quote(name), key_hex, kind)


def parse_link(text):
    """Content of a QR code -> (type of the contact or 0 = channel, name, key); ValueError with the reason if it is neither."""
    head, _, query = text.strip().partition("?")
    what = head[11:].strip("/").lower()
    if not head.lower().startswith("meshcore://") or what not in ("channel/add", "contact/add"):
        raise ValueError("This is no channel or contact of MeshCore")
    q = {}
    for part in query.split("&"):
        k, _, v = part.partition("=")
        q[k] = v
    raw = q.get("name", "").replace("+", " ").encode().split(b"%")
    name = raw[0]
    for p in raw[1:]:
        try:
            name += bytes((int(p[:2], 16),)) + p[2:]
        except ValueError:
            name += b"%" + p
    name = cut(clean(decode(name)), 31)
    channel = what == "channel/add"
    try:
        key = unhex(q.get("secret" if channel else "public_key", ""))
        kind = 0 if channel else int(q.get("type") or CHAT)
    except ValueError:
        key, kind = b"", 0
    if not name or len(key) != (16 if channel else 32) or not channel and kind not in TYPES:
        raise ValueError("The code is not complete")
    return kind, name, key


def pad(text, size):
    """UTF-8, filled up with NUL, never cut off in the middle of a character."""
    return cut(text, size).encode() + bytes(size - len(cut(text, size).encode()))


def cut(text, size):
    """The longest start of the text that has at most `size` bytes."""
    if len(text.encode()) <= size:
        return text
    n = min(len(text), size)
    while len(text[:n].encode()) > size:
        n -= 1
    return text[:n]


def get_contacts(since=0):
    return b"\x04" + (struct.pack("<I", since) if since else b"")


def send_dm(key_hex, text, ts, attempt=0):
    return bytes((2, 0, attempt)) + struct.pack("<I", ts) + unhex(key_hex[:12]) + text.encode()


def login(key_hex, password):
    """Login at a repeater by radio"""
    return b"\x1a" + unhex(key_hex) + password.encode()


def status_request(key_hex):
    return b"\x1b" + unhex(key_hex)


def send_command(key_hex, text):
    """Command line of a repeater; the node puts in the time itself"""
    return bytes((2, 1, 0)) + bytes(4) + unhex(key_hex[:12]) + text.encode()


def send_channel(idx, text, ts):
    return bytes((3, 0, idx)) + struct.pack("<I", ts) + text.encode()


def advert(flood):
    return b"\x07\x01" if flood else b"\x07"


def set_name(name):
    return b"\x08" + cut(name, 31).encode()


def set_tx_power(dbm):
    return b"\x0c" + struct.pack("<i", dbm)


def set_radio(khz, hz, sf, cr, repeat=0):
    """Without the last byte the node would switch off passing on messages."""
    return b"\x0b" + struct.pack("<IIBBB", khz, hz, sf, cr, repeat)


def set_position(lat, lon):
    return b"\x0e" + struct.pack("<ii", lat, lon)


def set_other(manual, telemetry, share_pos, acks):
    return bytes((38, manual, telemetry, share_pos, acks))


def set_path_hash(mode):
    return bytes((61, 0, mode))


def set_auto_add(bits, hops):
    return bytes((58, bits, hops))


def set_pin(pin):
    return b"\x25" + struct.pack("<I", pin)


def set_time(ts):
    return b"\x06" + struct.pack("<I", ts)


def set_var(name, value):
    return b"\x29" + (name + ":" + value).encode()


def reset_path(key_hex):
    return b"\x0d" + unhex(key_hex)


def remove_contact(key_hex):
    return b"\x0f" + unhex(key_hex)


def get_contact(key_hex):
    return b"\x1e" + unhex(key_hex)


def add_contact(key_hex, kind, name):
    """New contact without a route (255); the zeros are the route, the time of the last advert and the position."""
    return b"\x09" + unhex(key_hex) + bytes((kind, 0, 255)) + bytes(64) + pad(name, 31) + bytes(1 + 4 + 8)


def set_flags(raw, flags):
    """Contact as the node has sent it (P.CONTACT), with other flags. Without the time of the change: the node takes its own."""
    return b"\x09" + raw[1:34] + bytes((flags,)) + raw[35:144]


def telemetry_request(key_hex):
    return OWN_TELEMETRY + unhex(key_hex)


def discover(tag):
    """All repeaters, rooms and sensors in direct reach shall answer."""
    return bytes((0x37, 0x80, 1 << REPEATER | 1 << ROOM | 1 << SENSOR)) + struct.pack("<II", tag, 0)


def get_stats(part):
    return bytes((0x38, part))


def set_scope(name):
    """Default region of flood messages; an empty name switches it off."""
    name = name.strip().lstrip("#")
    if not name:
        return b"\x3f"
    return b"\x3f" + pad(name, 31) + name_key("#" + name)


def cli(command):
    return b"\x42" + command.encode()


def trace(tag, auth):
    # The firmware wants more than 10 bytes, hence the last one
    return b"\x24" + struct.pack("<II", tag, auth) + b"\0\0"


# ---------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------
def position(d, i):
    """(latitude, longitude) in millionths of a degree, None = not set"""
    if len(d) < i + 8:
        return None
    lat, lon = struct.unpack("<ii", d[i:i + 8])
    return (lat, lon) if (lat or lon) and abs(lat) <= 90000000 and abs(lon) <= 180000000 else None


def decimal(n, places):
    """52520000, 6 -> "52.520000", without floats"""
    s = str(abs(n))
    s = "0" * (places + 1 - len(s)) + s
    return ("-" if n < 0 else "") + s[:-places] + "." + s[-places:]


def integer(text, places):
    """"52.52", 6 -> 52520000; ValueError = no number"""
    text = text.strip()
    a, _, b = text.lstrip("+-").partition(".")
    if len(text) - len(text.lstrip("+-")) > 1 or not a + b or not all(["0" <= c <= "9" for c in a + b]) or len(a) > 6:
        raise ValueError
    n = int((a or "0") + (b + "0" * places)[:places])
    return -n if text[0] == "-" else n


def self_info(d):
    return {"acks": d[44], "share_pos": d[45], "telemetry": d[46], "manual": d[47], "radio": (_u32(d, 48), _u32(d, 52), d[56], d[57]),
            "pos": position(d, 36), "tx_power": d[2] - 256 if d[2] > 127 else d[2], "max_tx_power": d[3], "key": hexs(d[4:36]), "freq": _u32(d, 48) / 1000, "bw": _u32(d, 52) / 1000,
            "sf": d[56], "cr": d[57], "name": _text(d[58:])}


def device_info(d):
    out = {"version": d[1], "max_contacts": 0, "max_channels": 0, "build": "", "model": "", "firmware": ""}
    if len(d) >= 80:
        out.update(max_contacts=d[2] * 2, max_channels=d[3], build=_text(d[8:20]), model=_text(d[20:60]), firmware=_text(d[60:80]))
    if len(d) >= 81:                                        # from protocol version 9 and 10 on
        out["repeat"] = 1 if d[80] else 0
    if len(d) >= 82:
        out["path_hash"] = d[81]
    return out


def custom_vars(d):
    """"gps:1,gps_interval:0" -> dict"""
    return dict([p.split(":", 1) for p in _text(d[1:]).split(",") if ":" in p])


def battery(d):
    """-> (volt, percent); the same estimate as in the PC chat"""
    v = (d[1] | d[2] << 8) / 1000
    return v, (max(0, min(100, int((v - 3.3) / 0.9 * 100 + 0.5))) if v > 0 else None)


def channel_info(d):
    """-> (index, name, key)"""
    return d[1], _text(d[2:34]), bytes(d[34:50])


def hops(path_len):
    """None = no route known (flood), 0 = direct neighbour"""
    return None if path_len == 255 else path_len & 0x3F


def contact(d):
    """path: the repeaters on the way to the contact, the first one first (start of their keys)"""
    n, size = hops(d[35]) or 0, (d[35] >> 6) + 1
    way = [hexs(d[36 + i * size:36 + (i + 1) * size]) for i in range(n)] if n * size <= 64 else []
    return {"key": hexs(d[1:33]), "type": d[33], "flags": d[34], "path": way, "hops": hops(d[35]), "name": _text(d[100:132]), "seen": _u32(d, 132),
            "pos": position(d, 136), "mod": _u32(d, 144) if len(d) >= 148 else 0}


def message(d):
    """-> dict with "channel" or "key" (first 6 bytes, 12 characters), "text", "sent", "hops", "snr"; None = not text"""
    code, i, snr = d[0], 1, None
    if code in (DM_V3, CHANNEL_MSG_V3):
        snr = (d[1] - 256 if d[1] > 127 else d[1]) / 4
        i = 4
    out = {"snr": snr}
    if code in (CHANNEL_MSG, CHANNEL_MSG_V3):
        out["channel"] = d[i]
        i += 1
    elif code in (DM, DM_V3):
        out["key"] = hexs(d[i:i + 6])
        i += 6
    else:
        return None
    # 255 = sent directly to us, otherwise the number of repeaters on the way
    out["hops"] = 0 if d[i] == 255 else d[i] & 0x3F
    kind = d[i + 1]
    out["sent"] = _u32(d, i + 2)
    i += 6
    if kind == 2 and "key" in out:                           # message of a room: 4 bytes of the author's key
        out["author"] = hexs(d[i:i + 4])
        i += 4
    out["text"] = clean(decode(d[i:]))
    if kind == 1 and "key" in out:                           # answer of a repeater to a command: may have several lines
        out["cli"] = lines(d[i:])
    return out


def lines(raw):
    return "".join([ch if ch == "\n" or ord(ch) >= 32 else " " for ch in decode(raw)]).strip()


def radio_packet(d):
    """P_RADIO -> (type of the content, flood?, repeaters on the way, content), None = damaged. Flood: the repeaters that have
    passed it on so far; direct: those that still have to."""
    d = bytes(d[3:])
    if len(d) < 2:
        return None
    i = 5 if d[0] & 3 in (0, 3) else 1                      # with region: 4 bytes more
    if len(d) <= i or d[i] >> 6 == 3:
        return None
    size, n = (d[i] >> 6) + 1, d[i] & 0x3F
    i += 1
    if len(d) < i + n * size:
        return None
    return d[0] >> 2 & 15, d[0] & 3 < 2, [d[i + k * size:i + (k + 1) * size] for k in range(n)], d[i + n * size:]


def sealed_size(n):
    """Length of n bytes after the encryption"""
    return (n + 15) // 16 * 16


def is_channel_text(content, key, ts, text):
    """Is this content of a radio packet (type 5) the message `text` that was sent at `ts` in the channel with this key?"""
    if cryptolib is None or len(content) < 19 or len(content) % 16 != 3 or content[0] != hashlib.sha256(key).digest()[0]:
        return False
    plain = cryptolib.aes(key, 1).decrypt(content[3:])
    return plain[:4] == struct.pack("<I", ts) and plain[5:].rstrip(b"\0").endswith(b": " + text.encode())


def login_role(d):
    """P_LOGIN_OK -> admin | write | read | guest. Old repeaters do not say it: try as administrator."""
    if d[1] & 1 or len(d) < 13:
        return "admin"
    return ("guest", "read", "write", "admin")[d[12] & 3]


def repeater_status(d):
    """P_STATUS (struct RepeaterStats of the firmware) -> dict, None = too short. Older versions send less at the end."""
    d = bytes(d[8:])
    if len(d) < 48:
        return None
    v = struct.unpack("<HHhhIIIIIIIIHhHHII", d[:56] + bytes(max(0, 56 - len(d))))
    k = ("battery", "queue", "noise", "rssi", "recv", "sent", "air", "uptime", "sent_flood", "sent_direct", "recv_flood", "recv_direct", "events", "snr",
         "dup_direct", "dup_flood", "rx_air", "rx_errors")
    out = {k[i]: v[i] for i in range(len(k))}
    out["snr"] /= 4
    out["posts"], out["pushed"] = out["rx_air"] & 0xFFFF, out["rx_air"] >> 16         # a room has these two numbers here instead
    return out


LPP_GPS = 136                   # measured value: latitude and longitude in 1/10000 degree, altitude in cm


def _s8(b):
    return b - 256 if b > 127 else b


def stats(d):
    """STATS -> dict with the values of this part; {} = unknown or too short"""
    part = d[1] if len(d) > 1 else None
    size, fmt, names = {CORE: (11, "<HIHB", ("battery", "uptime", "errors", "queue")),
                        AIR: (14, "<hbbII", ("noise", "rssi", "snr", "air", "rx_air")),
                        PACKETS: (30, "<IIIIIII", ("recv", "sent", "sent_flood", "sent_direct", "recv_flood", "recv_direct", "rx_errors"))}.get(part, (999, "", ()))
    if len(d) < size:
        return {}
    v = struct.unpack(fmt, bytes(d[2:size]))
    out = {names[i]: v[i] for i in range(len(names))}
    if part == AIR:
        out["snr"] /= 4
    return out


def found(d):
    """P_CONTROL -> (tag, key, type, SNR here, dBm here, SNR there) of a node that answers a search, None = something else"""
    if len(d) < 4 + 6 + 8 or d[4] >> 4 != 9:
        return None
    return _u32(d, 6), hexs(d[10:42]), d[4] & 15, _s8(d[1]) / 4, _s8(d[2]), _s8(d[5]) / 4


# Measured values come in the format "Cayenne LPP": channel, type, value (big endian). type: (name, bytes per number, how many numbers,
# signed, divisor, decimals, unit)
LPP = {0: ("Digital input", 1, 1, 0, 1, 0, ""), 1: ("Digital output", 1, 1, 0, 1, 0, ""), 2: ("Analog input", 2, 1, 1, 100, 2, ""),
       3: ("Analog output", 2, 1, 1, 100, 2, ""), 100: ("Value", 4, 1, 0, 1, 0, ""), 101: ("Brightness", 2, 1, 0, 1, 0, "lx"), 102: ("Presence", 1, 1, 0, 1, 0, ""),
       103: ("Temperature", 2, 1, 1, 10, 1, "\u00b0C"), 104: ("Humidity", 1, 1, 0, 2, 1, "%"), 113: ("Acceleration", 2, 3, 1, 1000, 3, "g"),
       115: ("Air pressure", 2, 1, 0, 10, 1, "hPa"), 116: ("Voltage", 2, 1, 0, 100, 2, "V"), 117: ("Current", 2, 1, 0, 1000, 3, "A"),
       118: ("Frequency", 4, 1, 0, 1, 0, "Hz"), 120: ("Percentage", 1, 1, 0, 1, 0, "%"), 121: ("Altitude", 2, 1, 1, 1, 0, "m"),
       125: ("Concentration", 2, 1, 0, 1, 0, "ppm"), 128: ("Power", 2, 1, 0, 1, 0, "W"), 130: ("Distance", 4, 1, 0, 1000, 3, "m"),
       131: ("Energy", 4, 1, 0, 1000, 3, "kWh"), 132: ("Direction", 2, 1, 0, 1, 0, "\u00b0"), 133: ("Time", 4, 1, 0, 1, 0, ""),
       134: ("Rotation", 2, 3, 1, 100, 2, "\u00b0/s"), 135: ("Colour", 1, 3, 0, 1, 0, ""), 136: ("Position", 3, 3, 1, 10000, 4, ""), 142: ("Switch", 1, 1, 0, 1, 0, "")}


def telemetry(data, raw=None):
    """-> [(name, value with its unit, channel)]; stops at the first type it does not know, because its length is unknown.
    raw: dict that gets the numbers as they came, type -> list"""
    out, i = [], 0
    while i + 2 < len(data) and data[i]:                        # channel 0 = end
        t = LPP.get(data[i + 1])
        if t is None or i + 2 + t[1] * t[2] > len(data):
            break
        name, size, count, signed, div, places, unit = t
        nums = []
        for k in range(count):
            p = i + 2 + k * size
            v = 0
            for b in data[p:p + size]:
                v = v << 8 | b
            nums.append(v - (1 << size * 8) if signed and v >> size * 8 - 1 else v)
        if raw is not None:
            raw[data[i + 1]] = nums
        if data[i + 1] == LPP_GPS:
            text = "{:.4f}, {:.4f}, {:.0f} m".format(nums[0] / 10000, nums[1] / 10000, nums[2] / 100)
        else:
            text = " / ".join([("{:." + str(places) + "f}").format(n / div) if places else str(n) for n in nums]) + (" " + unit if unit else "")
        out.append((name, text, data[i]))
        i += 2 + size * count
    return out


def msg_sent(d):
    """-> (flood?, code of the confirmation, suggested waiting time in ms)"""
    return d[1] == 1, bytes(d[2:6]), _u32(d, 6)


def ack(d):
    """-> (code, travel time in ms or None)"""
    return bytes(d[1:5]), _u32(d, 5) if len(d) >= 9 else None


def scope(d):
    return _text(d[1:32]) if len(d) >= 48 else ""


def trace_data(d):
    """-> (tag, [(repeater, snr)], snr of the last hop)"""
    size = 1 << (d[3] & 3)
    n = d[2] // size
    tag = _u32(d, 4)
    i = 12
    names = [hexs(d[i + k * size:i + (k + 1) * size]) for k in range(n)]
    i += n * size
    snr = [(b - 256 if b > 127 else b) / 4 for b in d[i:i + n + 1]]
    return tag, [(names[k], snr[k] if k < len(snr) else None) for k in range(n)], snr[n] if len(snr) > n else None
