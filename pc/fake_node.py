"""
Simulated MeshCore node for tests and for trying things out on the PC: speaks the part of the companion protocol that the
messenger uses. Serves one client at a time and drops the old one for a new one, like the firmware does.

  python3 pc/fake_node.py [port]      runs until Ctrl-C; answers in channel "#test" and to direct messages
"""
import asyncio
import hashlib
import hmac
import struct
import sys
import time

import cryptolib

PUBLIC = bytes.fromhex("8b3387e9c5cdea6ac9e5edbaa115cd72")


def name_key(name):
    return hashlib.sha256(name.encode()).digest()[:16]


def pubkey(i):
    return bytes([0xA0 + i]) + hashlib.sha256(b"node%d" % i).digest()[1:]


class FakeNode:
    def __init__(self):
        self.connections = 0
        self.mute = set()                   # command codes that get no answer ("all" = none)
        self.refuse = {}                    # command code -> error code
        self.commands = []                  # received frames
        self.sent = []                      # texts of messages: ("dm", key6, text) | ("channel", slot, text)
        self.version = 14
        self.name = "Büro Node"
        self.tx_power = 20
        self.scope = ""
        self.radio_params = [869618, 62500, 8, 8]
        self.other = [0, 0, 1, 0]           # manual add, telemetry, position in adverts, extra confirmations
        self.repeat, self.path_hash = 0, 0
        self.auto_add = [0, 0]              # bits, distance; None = older firmware
        self.vars = {"gps": "0"}
        self.sky = None                     # what the GPS receiver finds: (latitude, longitude, altitude in cm), None = no satellites
        self.altitude = 0
        self.pin, self.clock = 123456, None
        self.channels = {0: ("Public", PUBLIC), 1: ("#test", name_key("#test")), 7: ("Familie", b"K" * 16)}
        self.contacts = {}                  # i -> [name, type, last advert, path length, lastmod]
        self.pos = (52520000, 13405000)     # Berlin, Alexanderplatz; positions of contacts:
        self.places = {0: (52530000, 13380000), 2: (52508300, 13335300), 3: (52400000, 13060000), 4: (52455000, 13573000)}
        self.keys = {}                      # i -> public key of contacts that were added
        self.flags = {}                     # i -> flags of a contact, bit 0 = favourite
        self.uptime = 90000                 # statistics of the radio; None = older firmware
        self.reach = {2: (9.5, -87, 6.25), 21: (-7.5, -118, -3.0)}      # nodes in direct reach: SNR here, dBm here, SNR there
        self.room_role = 2                  # what the password "raum" allows: 2 = write, 0 = read only
        self.password, self.remembers = "geheim", False         # of the repeaters
        self.radio_time = 0.1               # seconds until a repeater answers
        self.remote = []                    # commands that reached a repeater
        self.queue = []                     # messages the node has kept
        self.ack_after = 0.15               # seconds until a direct message is confirmed, None = never
        self.echo = False
        self.relays = [b"\xa2", b"\x3f", b"\xa2\x3f"]        # ways on which own flood messages are heard again
        self.radio = True                   # reports received packets
        self.writer = None
        self.server = None
        self.port = 0
        now = int(time.time())
        for i, (n, t, age, path) in enumerate((("Alice", 1, 60, 0), ("Jörg Süd 🚲", 1, 4000, 2), ("RP-Turm", 2, 300, 1), ("Raum Nord", 3, 90000, 255),
                                              ("Wetter Dach", 4, 700, 3))):
            self.contacts[i] = [n, t, now - age, path, now - age]

    def key(self, i):
        return self.keys.get(i) or pubkey(i)

    # ---- frames
    def contact(self, i, code=3):
        n, t, seen, path, mod = self.contacts[i]
        way = b"" if path == 255 else bytes([self.key(2)[0], 0x3F, 0xA3][:path])
        return (bytes([code]) + self.key(i) + bytes([t, self.flags.get(i, 0), path]) + way.ljust(64, b"\0") + n.encode()[:31].ljust(32, b"\0") + struct.pack("<IiiI", seen, *self.places.get(i, (0, 0)), mod))

    @staticmethod
    def dm(i, text, sent=0, path=255, snr=None):
        head = b"\x07" if snr is None else bytes([16, int(snr * 4) & 255, 0, 0])
        return head + pubkey(i)[:6] + bytes([path, 0]) + struct.pack("<I", sent) + (text if isinstance(text, bytes) else text.encode())

    @staticmethod
    def channel(slot, text, sent=0, path=2, snr=None):
        head = b"\x08" if snr is None else bytes([17, int(snr * 4) & 255, 0, 0])
        return head + bytes([slot, path, 0]) + struct.pack("<I", sent) + (text if isinstance(text, bytes) else text.encode())

    def push(self, frame):
        if self.writer:
            self.writer.write(b">" + struct.pack("<H", len(frame)) + frame)

    def incoming(self, frame):
        """A message arrives over the air."""
        self.queue.append(frame)
        self.push(b"\x83")

    def hear(self, kind, content, way=b"", route=1, delay=0.05):
        """The radio of the node receives a packet."""
        if self.radio:
            raw = bytes([kind << 2 | route]) + (bytes(4) if route in (0, 3) else b"") + bytes([len(way)]) + way + content
            if len(raw) + 3 <= 176:
                asyncio.get_running_loop().call_later(delay, self.push, b"\x88\x1a\xa5" + raw)

    @staticmethod
    def seal(key, ts, text):
        plain = ts + b"\0" + text.encode()
        data = cryptolib.aes(key, 1).encrypt(plain + bytes(-len(plain) % 16))
        return hmac.new(key.ljust(32, b"\0"), data, "sha256").digest()[:2] + data

    def kick(self):
        if self.writer:
            self.writer.close()

    # ---- commands
    def answer(self, d):
        c = d[0]
        if c in self.refuse:
            return [bytes([1, self.refuse[c]])]
        if c in (1, 39) and self.vars.get("gps") == "1" and self.sky:
            self.pos, self.altitude = self.sky[:2], self.sky[2]
        if c == 1:
            manual, tele, share, acks = self.other
            return [bytes([5, 1, self.tx_power & 255, 22]) + pubkey(20) + struct.pack("<ii", *self.pos) + bytes([acks, share, tele, manual])
                    + struct.pack("<IIBB", *self.radio_params) + self.name.encode()]
        if c == 22:
            return [bytes([13, self.version, 175, 40]) + bytes(4) + b"03-Dec-2026\0" + b"Heltec V4".ljust(40, b"\0") + b"v1.19.0".ljust(20, b"\0")
                    + (bytes([self.repeat, self.path_hash]) if self.version >= 10 else b"")]
        if c == 5:
            return [b"\x09" + struct.pack("<I", int(time.time()))]
        if c == 20:
            return [b"\x0c" + struct.pack("<H", 3982)]
        if c == 31:
            if d[1] >= 40:
                return [b"\x01\x02"]
            n, k = self.channels.get(d[1], ("", bytes(16)))
            return [bytes([18, d[1]]) + n.encode().ljust(32, b"\0") + k]
        if c == 32:
            n = d[2:34].split(b"\0")[0].decode()
            self.channels.pop(d[1], None)
            if n:
                self.channels[d[1]] = (n, d[34:50])
            return [b"\0"]
        if c == 4:
            since = struct.unpack("<I", d[1:5])[0] if len(d) >= 5 else 0
            lst = [i for i, x in sorted(self.contacts.items()) if x[4] > since]
            newest = max([self.contacts[i][4] for i in lst] or [0])
            return [b"\x02" + struct.pack("<I", len(lst))] + [self.contact(i) for i in lst] + [b"\x04" + struct.pack("<I", newest)]
        if c == 30:
            return [self.contact(i) for i in self.contacts if self.key(i) == d[1:33]] or [b"\x01\x02"]
        if c == 9:                          # as in the firmware: 1 + 32 + type, flags, route length + 64 + 32 + 4, then 8 for the position
            assert len(d) == 144
            for i in self.contacts:         # known: only the flags are changed here, everything else has to stay
                if self.key(i) == d[1:33]:
                    assert d[1:34] + d[35:144] == self.contact(i)[1:34] + self.contact(i)[35:144]
                    self.flags[i] = d[34]
                    self.contacts[i][4] = int(time.time())
                    return [b"\0"]
            assert d[36:100] == bytes(64)
            i = 100 + len(self.keys)
            self.keys[i] = d[1:33]
            self.contacts[i] = [d[100:132].split(b"\0")[0].decode(), d[33], struct.unpack("<I", d[132:136])[0], d[35], int(time.time())]
            return [b"\0"]
        if c in (13, 15):
            for i in list(self.contacts):
                if self.key(i) == d[1:33]:
                    if c == 15:
                        del self.contacts[i]
                    else:
                        self.contacts[i][3] = 255
                    return [b"\0"]
            return [b"\x01\x02"]
        if c == 56 and self.uptime is not None:
            self.uptime += 60
            return [bytes([24, d[1]]) + (struct.pack("<HIHB", 3982, self.uptime, 0, 1), struct.pack("<hbbII", -108, -87, 26, self.uptime // 50, self.uptime // 10),
                                         struct.pack("<7I", 48211, 2087, 1900, 187, 40110, 8101, 14))[d[1]]]
        if c == 55:
            assert d[1:3] == b"\x80\x1c"
            for n, (i, (snr, dbm, there)) in enumerate(self.reach.items()):
                asyncio.get_running_loop().call_later(0.1 + n * 0.1, self.push, struct.pack("<BbbB", 0x8E, int(snr * 4), dbm, 0) + bytes([0x92]) +
                                                      struct.pack("<b", int(there * 4)) + d[3:7] + self.key(i))
            return [b"\0"]
        if c == 39:                         # measured values: Cayenne LPP
            values = b"\x01\x74\x01\x8e" + b"\x01\x67\xff\xe7"
            if len(d) == 4:
                if self.vars.get("gps") == "1":     # without satellites: the stored position, altitude 0
                    values += b"\x01\x88" + b"".join(v.to_bytes(3, "big", signed=True) for v in (self.pos[0] // 100, self.pos[1] // 100, self.altitude))
                self.push(b"\x8b\0" + pubkey(20)[:6] + values)
                return []
            i = next((i for i in self.contacts if self.key(i) == d[4:36]), None)
            if i is None:
                return [b"\x01\x02"]
            if i in (0, 4):                 # the others do not allow it
                values += b"\x02\x68\x5b\x01\x73\x27\x94\x01\x88" + (525200).to_bytes(3, "big") + (134050).to_bytes(3, "big") + (3400).to_bytes(3, "big")
                asyncio.get_running_loop().call_later(self.radio_time, self.push, b"\x8b\0" + d[4:10] + values)
            return [b"\x06\x00" + d[4:8] + struct.pack("<I", 900)]
        if c in (26, 27) or c == 2 and d[1] == 1:
            return self.repeater(c, d)
        if c == 2:
            text = d[13:].decode()
            self.sent.append(("dm", d[7:13], text))
            code = hashlib.sha256(d).digest()[:4]
            i = next((i for i in self.contacts if self.key(i)[:6] == d[7:13]), None)
            sealed = d[7:8] + pubkey(20)[:1] + self.seal(b"S" * 16, d[3:7], text)
            path = self.contacts[i][3] if i is not None else 0
            if path == 255:
                for w in self.relays:
                    self.hear(2, sealed, w)
            else:                           # known route: every repeater takes itself off the way
                for n in range(path):
                    self.hear(2, sealed, bytes(range(n)), 2)
            loop = asyncio.get_running_loop()
            if self.ack_after is not None:
                loop.call_later(self.ack_after, self.push, b"\x82" + code + struct.pack("<I", 420))
            if self.echo:
                i = next((i for i in self.contacts if pubkey(i)[:6] == d[7:13]), None)
                if i is not None:
                    loop.call_later(1.5, self.incoming, self.dm(i, "Echo: " + text, int(time.time()), 1, 7.5))
            return [b"\x06\x01" + code + struct.pack("<I", 500)]
        if c == 3:
            text = d[7:].decode()
            self.sent.append(("channel", d[2], text))
            name, key = self.channels[d[2]]
            head = hashlib.sha256(key).digest()[:1]
            self.hear(5, head + self.seal(key, d[3:7], "Other: " + text + "?"), b"\x77")       # somebody else in the same second
            for w in self.relays:
                self.hear(5, head + self.seal(key, d[3:7], self.name + ": " + text), w, 0 if self.scope else 1)
            if self.echo:
                asyncio.get_running_loop().call_later(1.5, self.incoming, self.channel(d[2], "Alice: Gehört, @[{}]: {}".format(self.name, text), int(time.time()), 2, -3.25))
            return [b"\0"]
        if c == 10:
            return [self.queue.pop(0) if self.queue else b"\x0a"]
        if c == 7:
            return [b"\0"]
        if c == 8:
            self.name = d[1:].decode()
            return [b"\0"]
        if c == 12:
            self.tx_power = struct.unpack("<b", d[1:2])[0]
            return [b"\0"]
        if c == 11:                         # as in the firmware: without the last byte passing on is switched off
            khz, hz, sf, cr = struct.unpack("<IIBB", d[1:11])
            repeat = d[11] if len(d) > 11 else 0
            if repeat and khz not in (433000, 869495, 918000) or not (150000 <= khz <= 2500000 and 7000 <= hz <= 500000 and 5 <= sf <= 12 and 5 <= cr <= 8):
                return [b"\x01\x06"]
            self.radio_params, self.repeat = [khz, hz, sf, cr], repeat
            return [b"\0"]
        if c == 14:
            self.pos = struct.unpack("<ii", d[1:9])
            return [b"\0"]
        if c == 38:
            assert len(d) == 5
            self.other = list(d[1:5])
            return [b"\0"]
        if c == 61 and self.version >= 10:
            assert d[1] == 0 and d[2] < 3
            self.path_hash = d[2]
            return [b"\0"]
        if c == 58 and self.auto_add:
            self.auto_add = list(d[1:3])
            return [b"\0"]
        if c == 59 and self.auto_add:
            return [bytes([25] + self.auto_add)]
        if c == 37:
            self.pin = struct.unpack("<I", d[1:5])[0]
            return [b"\0"]
        if c == 6:
            ts = struct.unpack("<I", d[1:5])[0]
            if self.clock and ts < self.clock:
                return [b"\x01\x06"]
            self.clock = ts
            return [b"\0"]
        if c == 40:
            return [b"\x15" + ",".join(k + ":" + v for k, v in self.vars.items()).encode()]
        if c == 41:
            k, v = d[1:].decode().split(":")
            if k not in self.vars:
                return [b"\x01\x06"]
            self.vars[k] = v
            return [b"\0"]
        if c == 63:
            self.scope = d[1:32].split(b"\0")[0].decode() if len(d) > 1 else ""
            return [b"\0"]
        if c == 64:
            return [b"\x1c" + self.scope.encode().ljust(31, b"\0") + bytes(16) if self.scope else b"\x1c"]
        if c == 66:
            if self.version < 14:
                return [b"\x01\x01"]
            cmd = d[1:].decode()
            return [b"\x1d" + {"get wifi.status": "> connected", "get wifi.ssid": "> Heimnetz", "get wifi.ip": "> 192.0.2.9", "ver": "v1.19.0"}.get(
                cmd, "OK" if cmd.startswith("set ") else "Unknown command").encode()]
        if c == 36:
            tag = d[1:5]
            asyncio.get_running_loop().call_later(0.2, self.push, bytes([0x89, 0, 2, 0]) + tag + bytes(4) + b"\xa2\x3f" + bytes([22, 0xF6, 30]))
            return [b"\x06\0" + tag + struct.pack("<I", 800)]
        if c == 19:
            asyncio.get_running_loop().call_later(0.05, self.kick)
            return []
        return [b"\x01\x01"]

    def repeater(self, c, d):
        """Login, status and commands at a repeater. As in the firmware: silence for a wrong password or without a login."""
        key = d[7:13] if c == 2 else d[1:7]
        if not any(self.key(i)[:6] == key for i in self.contacts):
            return [b"\x01\x02"]
        later = asyncio.get_running_loop().call_later
        if c == 26:
            pw = d[33:].decode()
            if pw == self.password or not pw and self.remembers:
                self.remembers = True
                later(self.radio_time, self.push, b"\x85\x01" + key + bytes(4) + b"\x03\x02")
            elif pw == "raum":
                later(self.radio_time, self.push, b"\x85" + bytes([0 if self.room_role else 2]) + key + bytes(4) + bytes([self.room_role, 2]))
            elif pw == "gast":
                later(self.radio_time, self.push, b"\x85\x00" + key + bytes(4) + b"\x00\x02")
        elif c == 27:
            st = struct.pack("<HHhhIIIIIIIIHhHHII", 4012, 0, -112, -87, 48211, 20877, 5400, 1036800, 19000, 1877, 40110, 8101, 0, 26, 312, 9120, 16000, 14)
            later(self.radio_time, self.push, b"\x87\0" + key + st + bytes(4))
        elif self.remembers:
            cmd = d[13:].decode()
            self.remote.append(cmd)
            text = {"ver": "v1.19.0 (Build: 03-Dec-2026)", "clock": "14:05 - 27/12/2026 UTC", "get radio": "> 869.618,62.5,8,8", "advert": "OK - Advert sent",
                    "neighbors": "A0{}:120:38\nDEADBEEF:45:-10".format(self.key(0)[1:4].hex().upper())}.get(cmd, "OK" if cmd.startswith("set ") else "Unknown command")
            if cmd != "reboot":
                later(self.radio_time, self.incoming, b"\x10\x14\0\0" + key + b"\xff\x01" + struct.pack("<I", int(time.time())) + text.encode())
        return [b"\x06\x00" + d[1:5] + struct.pack("<I", 900)]

    async def _client(self, reader, writer):
        self.connections += 1
        if self.writer:
            self.writer.close()
        self.writer = writer
        try:
            while True:
                head = await reader.readexactly(3)
                d = await reader.readexactly(head[1] | head[2] << 8)
                self.commands.append(d)
                if d[0] in self.mute or "all" in self.mute:
                    continue
                for f in self.answer(d):
                    writer.write(b">" + struct.pack("<H", len(f)) + f)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            writer.close()

    async def start(self, port=0):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        self.kick()
        await asyncio.sleep(0.02)


def demo_messages(node):
    """Some conversation for pictures and for trying things out."""
    now = int(time.time())
    C, D = node.channel, node.dm
    node.queue += [
        C(0, "Bergfunk: Moin zusammen, ist jemand aus Norddorf da?", now - 7200, 3, 4.5),
        C(0, "Jörg Süd 🚲: Moin! Ich höre dich über zwei Repeater. Grüße aus Südstadt, schöne Feiertage 👍", now - 7000, 2, 6.25),
        C(1, "Alice: Test 1 2 3", now - 5000, 1, 9.0),
        C(1, "Bastler: Büro Node, kommst du durch? Hier ist der Link zur Anleitung: https://example.org/a/very/long/address/that/does/not/fit/in/one/line", now - 4000, 4, -7.5),
        C(7, "Mama: Essen ist um 18 Uhr fertig", now - 3000, 255, 11.0),
        D(0, "Hallo, hast du das neue Gerät schon aufgebaut?", now - 2500, 255, 10.5),
        D(1, "Übrigens: Der Repeater am Turm läuft wieder. Außerdem brauchen wir für den Mast noch größere Schellen.", now - 900, 2, 3.0),
    ]


if __name__ == "__main__":
    async def run():
        n = await FakeNode().start(int(sys.argv[1]) if len(sys.argv) > 1 else 5000)
        n.echo = True
        demo_messages(n)
        print("simulated node on 127.0.0.1:{}".format(n.port))
        while True:
            await asyncio.sleep(3600)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
