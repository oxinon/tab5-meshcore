"""
MeshCore messenger: connection to the node, channels, contacts, messages. Knows nothing about display and web.

run(cfg) owns the connection: connect -> session -> wait -> connect again. A node serves exactly one network client; a new one
makes it close the existing connection. So that two clients do not throw each other out forever, there is a longer
pause after three short sessions. The phone app over Bluetooth works at the same time, unless the Tab5 itself uses Bluetooth.

Actions return (ok, text) and never raise; the texts are translated in the browser (lang/de-app.js).
"""

import asyncio
import hashlib
import os

import ble_port
import hal
import mesh_proto as P
import mesh_store
import ntp_clock
import repeater
import usb_port
from hal import ticks_add, ticks_diff, ticks_ms
from mesh_link import BleLink, Link, LinkError, Timeout, UsbLink
from mesh_text import clean, contains, decode, mentions

RETRY_S = (3, 6, 12, 24, 30)
USB = "usb"                     # (USB, 0) as the target: node at the USB socket
BT = "bt"                       # (BT, (kind of address, address, PIN)): node over Bluetooth
HEARTBEAT_S = 15
SHORT_SESSION_S = 30            # thrown out faster than this = suspicious
DISPLACED_S = 60
RESCAN_S = 600
CONTACTS_S = 5                  # adverts often come in bursts
NO_DM = (P.REPEATER, P.SENSOR)
FAV = "fav"                     # contact_list: only the favourites
STATS_S = 120                   # one value of the history of the radio
TREND = 360                     # values, 12 hours
NEAR_MS = 10000                 # the answers to a search come with random delays
NOTES = 30
USB_SILENT = 2                  # connections over USB without any answer, then the node gets its power switched off and on
MOVED = 100                     # millionths of a degree, about 10 m: GPS always wavers, less does not count as a new position
ECHO_S = 60                     # so long repeaters are counted that pass on an own message


def new_key():
    """Random channel key (hex). The time of the request is mixed in, in case the random numbers of the chip are weak."""
    return P.hexs(hashlib.sha256(os.urandom(32) + str(hal.ticks_us()).encode()).digest()[:16])


class Mesh:
    def __init__(self, path):
        self.store = mesh_store.Store(path)
        self.link = None
        self.state = "off"      # off | connecting | loading | online | lost | displaced
        self.text = "No node address set"
        self.info = {}          # name, key, tx_power, max_tx_power, freq, bw, sf, cr, firmware, build, model, version, ...
        self.battery = None     # (volt, percent)
        self.scope = ""
        self.has_scope = False
        self.extra = {}         # further settings, for node_settings: "add": (bits, distance), "vars": {name: value}
        self.wifi = {}
        self.channels = {}      # slot -> {"name", "key", "chat"}
        self.contacts = {}      # public key -> contact (mesh_proto.contact)
        self.notes = []         # (time, text)
        self.ver = 0            # counts every change
        self.contacts_ver = 0
        self.on_change = None   # f()
        self.created = None    # chat id of the channel created last
        self.on_alert = None    # f("dm" | "mention" | "channel")
        self.names = ()         # further names that count as "me"
        self.days = 90
        self.loaded = False
        self._target = ("", 0)
        self._wake = False
        self._restart = False
        self._waiting = False
        self._contacts_changed = False
        self._lastmod = 0
        self._buffered = False
        self._acks = []         # confirmations that came before the answer of the node
        self._open = []         # own messages waiting for a confirmation: (code, chat, msg, deadline, route)
        self._echoes = []       # own messages whose repetitions are counted: see _listen()
        self._radio = False     # the node reports what its radio receives
        self._trace = None
        self._last_ts = 0
        self.repeaters = repeater.Repeaters(self)
        self.pos_msg = 0        # own position in messages: 0 no, 1 direct messages, 2 all
        self.on_setting = None  # f(pos_msg) -> "" or the reason why it could not be saved
        self._fix = False       # the GPS receiver of the node has found its position
        self.full = False       # the node could not add a new contact
        self.stats = {}         # statistics of the radio, see mesh_proto.stats; "tele": measured values of the node
        self.trend = []         # [noise floor, airtime in percent] or None, every STATS_S seconds
        self._slot = None
        self._air = None        # (running time, airtime) at the last value
        self.near = {"busy": False, "at": 0, "tag": 0, "list": {}}     # search for nodes in direct reach: key -> (type, SNR here, dBm, SNR there)

    # ---- helpers ----------------------------------------------------
    @property
    def online(self):
        return self.state == "online"

    def changed(self):
        self.ver += 1
        if self.on_change:
            self.on_change()

    def _set(self, state, text):
        if (state, text) != (self.state, self.text):
            self.state, self.text = state, text
            self.changed()

    def note(self, text):
        self.notes.append((ntp_clock.unix_time(), text))
        del self.notes[:-NOTES]
        self.changed()

    def _stamp(self):
        """Time of an own message; strictly increasing, because recipients drop repeated messages."""
        self._last_ts = max(int(ntp_clock.unix_time()), self._last_ts + 1)
        return self._last_ts

    def slot_of(self, chat_id):
        for idx, c in self.channels.items():
            if c["chat"] == chat_id:
                return idx
        return None

    def contact_of(self, chat_id):
        key = chat_id[2:]
        c = self.contacts.get(key)
        if c is None and key:
            for k, x in self.contacts.items():
                if k.startswith(key):
                    return x
        return c

    def chat_name(self, chat_id):
        if mesh_store.is_dm(chat_id):
            c = self.contact_of(chat_id)
            return (c and c["name"]) or (self.store.chats.get(chat_id) or {}).get("name") or chat_id[2:14]
        idx = self.slot_of(chat_id)
        return self.channels[idx]["name"] if idx is not None else ""

    def chat_list(self):
        """Ids: channels by slot, then conversations: favourites first, then the latest."""
        out = [self.channels[i]["chat"] for i in sorted(self.channels)]
        dms = [c for c in self.store.chats.values() if mesh_store.is_dm(c["id"]) and c["msgs"]]
        dms.sort(key=lambda c: (not self.is_fav(self.contact_of(c["id"])), -c["msgs"][-1]["id"]))
        return out + [c["id"] for c in dms]

    def unread(self):
        """-> (unread messages, chats with a direct message or a mention)"""
        n = m = 0
        for cid in self.chat_list():
            c = self.store.chats.get(cid)
            if c and c["unread"]:
                n += c["unread"]
                m += 1 if c["mention"] or mesh_store.is_dm(cid) else 0
        return n, m

    @staticmethod
    def is_fav(c):
        return bool(c and c.get("flags", 0) & P.FAVOURITE)

    def way(self, key):
        """The repeaters on the way to a contact: [(start of the key, contact or None, unambiguous?)]. The node only knows the first
        bytes of their keys; if several fit, the one heard last is taken."""
        c = self.contacts.get(key)
        out = []
        for h in (c or {}).get("path", ()):
            fits = [x for k, x in self.contacts.items() if k.startswith(h) and x["type"] in (P.REPEATER, P.ROOM)]
            fits.sort(key=lambda x: -x["seen"])
            out.append((h, fits[0] if fits else None, len(fits) == 1))
        return out

    def way_points(self, key):
        """Positions on the way from the own node to a contact, None = position not known"""
        c = self.contacts.get(key)
        if c is None or c["hops"] is None:
            return []
        return [self.info.get("pos")] + [x and x.get("pos") for _h, x, _s in self.way(key)] + [c.get("pos")]

    def contact_list(self, kind=None, query=""):
        """Contacts: favourites first, then the last heard. kind: type, FAV or None, query: part of the name"""
        out = [c for c in self.contacts.values() if kind is None or c["type"] == kind or kind == FAV and self.is_fav(c)]
        if query:
            out = [c for c in out if contains(c["name"], query.strip())]
        out.sort(key=lambda c: (not self.is_fav(c), -c["seen"]))
        return out

    def max_bytes(self, chat_id, again=False):
        """In channels the firmware puts "<name>: " in front and cuts off whatever is too long. The own position needs room too."""
        n = P.MAX_TEXT - (0 if again else len(self.place(chat_id)))
        if mesh_store.is_dm(chat_id):
            return n
        return n - len((self.info.get("name", "") + ": ").encode())

    @property
    def gps(self):
        """None = the node has no receiver | off | search | fix"""
        v = (self.extra.get("vars") or {}).get("gps")
        return None if v is None else "off" if v == "0" else "fix" if self._fix else "search"

    def place(self, chat_id):
        """What is added to a message in this chat: " (52.52000, 13.40500)" or "". MeshCore has no field for it, only adverts have one.
        While the receiver is searching, the node still reports an old position: that one is not sent."""
        pos = self.info.get("pos")
        if not self.pos_msg or not pos or self.gps == "search":
            return ""
        if self.pos_msg == 1:                   # a room is read by many: no direct message
            c = self.contact_of(chat_id) if mesh_store.is_dm(chat_id) else None
            if c is None or c["type"] != P.CHAT:
                return ""
        return " ({}, {})".format(P.decimal(pos[0], 6)[:-1], P.decimal(pos[1], 6)[:-1])

    def can_write(self, chat_id):
        """-> "" or the reason why nothing can be written here"""
        if mesh_store.is_dm(chat_id):
            c = self.contact_of(chat_id)
            if c is None:
                return "The sender is not in your contacts"
            if c["type"] in NO_DM:
                return "Repeaters and sensors take no messages"
            if c["type"] == P.ROOM and self.repeaters.session(c["key"])["role"] in ("guest", "read"):
                return "You can only read in this room"
        elif self.slot_of(chat_id) is None:
            return "The channel does not exist any more"
        return ""

    # ---- connection -------------------------------------------------
    def configure(self, host, port, names=(), days=90, pos_msg=0):
        self.names, self.days, self.pos_msg = tuple(names), days, pos_msg
        if (host, port) != self._target:
            self._target = (host, port)
            self.reconnect()

    def reconnect(self):
        self._restart = self._wake = True

    async def _pause(self, seconds):
        end = ticks_add(ticks_ms(), int(seconds * 1000))
        while not self._wake and ticks_diff(end, ticks_ms()) > 0:
            await hal.sleep_ms(100)
        self._wake = False

    async def run(self):
        await self.store.load()
        self.loaded = True
        self.changed()
        failed = kicks = silent = 0
        while True:
            host, port = self._target
            self._restart = self._wake = False
            usb, bt = (host, port) == (USB, 0), host == BT
            if not usb:
                usb_port.release()
            if not bt:
                ble_port.release()
            if not host:
                self._set("off", "No node address set")
                await self._pause(5)
                continue
            if bt:
                self._set("connecting", "Connecting over Bluetooth")
            elif not usb:
                self._set("connecting", "Connecting to {}:{}".format(host, port))
            elif not failed:
                self._set("connecting", "Connecting to the node at the USB socket")
            link = (UsbLink if usb else BleLink if bt else Link)(self._push)
            try:
                await link.open(host, port)
            except LinkError as e:
                wait = 1 if usb else RETRY_S[min(failed, len(RETRY_S) - 1)]     # USB: notice a node that is plugged in
                failed += 1
                self._set("lost", "Node not reachable: {}".format(e))
                await self._pause(wait)
                continue
            failed = 0
            started = ticks_ms()
            self.link = link
            asyncio.create_task(link.receive())
            try:
                why = await self._session(link)
            except LinkError as e:
                why = str(e)
            except Exception as e:              # an answer that cannot be read must not end the messenger
                why = "error: " + repr(e)
            self.link = None
            kicked = link.closed_by_node
            link.close()
            self._give_up_waiting()
            self._check_echoes(True)
            self._radio = False
            # After a restart of the Tab5 a node may be there but mute; seen with a Heltec V4, helped by a new start
            silent = silent + 1 if usb and not link.heard and not self._restart else 0
            if silent >= USB_SILENT:
                silent = 0
                print("mesh: node at the USB socket is mute, power off and on")
                usb_port.power_off()
            if self._restart:
                kicks = 0
                continue
            print("mesh: connection ended:", why)
            if kicked:
                kicks = kicks + 1 if ticks_diff(ticks_ms(), started) < SHORT_SESSION_S * 1000 else 1
            else:
                kicks = 0
            if kicks >= 3:
                self._set("displaced", "Another network client is using the node")
                await self._pause(DISPLACED_S)
            else:
                self._set("lost", "Connection lost: {}".format(why))
                await self._pause(3)

    async def _session(self, link):
        """Everything on an established connection; returns the reason when it is over."""
        self._set("loading", "Loading channels and contacts")
        self._waiting = self._contacts_changed = self._fix = False
        await self._read_self()
        await self._read_device()
        if not ntp_clock.is_synced():           # messages need a time; the node usually has one
            d = await self._request(P.GET_TIME, (P.CURR_TIME, P.ERR))
            if d[0] == P.CURR_TIME and P._u32(d, 1) > 1767225600:
                ntp_clock.set_from_unix(P._u32(d, 1), "MeshCore node")
        await self._heartbeat()
        await self._read_wifi()
        d = await self._request(P.GET_SCOPE, (P.FLOOD_SCOPE, P.ERR))
        self.has_scope = d[0] == P.FLOOD_SCOPE
        self.scope = P.scope(d) if self.has_scope else ""
        await self._read_extra()
        await self._load_channels()
        await self._load_contacts()
        await self._read_gps()
        # Only now: the node gives out each message once, without the channels they could not be assigned
        self._buffered = True
        try:
            await self._fetch()
        finally:
            self._buffered = False
        self._set("online", "Connected")

        beat = scan = near = ticks_ms()
        stat, stats_ok = None, True
        while not self._restart:
            if not link.alive:
                return "closed by the node" if link.closed_by_node else "connection lost"
            now = ticks_ms()
            if self._waiting:
                await self._fetch()
            self._check_acks()
            self._check_echoes()
            if self._contacts_changed and ticks_diff(now, near) >= CONTACTS_S * 1000:
                near = now
                self._contacts_changed = False
                await self._load_contacts(True)
            if ticks_diff(now, beat) >= HEARTBEAT_S * 1000:
                beat = now
                try:
                    await self._heartbeat()
                except Timeout:
                    await self._heartbeat()     # second try, then the connection counts as dead
                await self._read_gps()
            if stats_ok and (stat is None or ticks_diff(now, stat) >= STATS_S * 1000):
                stat = now
                stats_ok = await self.read_stats()
                if stats_ok:
                    self._keep_trend()
            if ticks_diff(now, scan) >= RESCAN_S * 1000:
                scan = now
                await self._load_channels()     # changed in the phone app?
                await self._load_contacts()
            await hal.sleep_ms(100)
        return "new settings"

    async def _read_self(self):
        d = await self._request(P.APP_START, (P.SELF_INFO, P.ERR))
        if d[0] == P.SELF_INFO:
            self.info.update(P.self_info(d))
            self.changed()

    async def _read_gps(self):
        """The node only tells its position when asked. With the receiver switched on it is asked again and again."""
        if self.gps in (None, "off"):
            self._fix = False
            return
        d = await self._request(P.APP_START, (P.SELF_INFO, P.ERR))
        new, old = P.self_info(d)["pos"] if d[0] == P.SELF_INFO else None, self.info.get("pos")
        if new and new != old:
            found, self._fix = self._fix, True  # it only changes by itself if the receiver has found it
            if not old or not found or abs(new[0] - old[0]) > MOVED or abs(new[1] - old[1]) > MOVED:
                self.info["pos"] = new
                self.changed()
        if self.link:                           # the altitude is in the measured values, see _push
            await self.link.push_out(P.OWN_TELEMETRY)

    async def _read_device(self):
        d = await self._request(P.DEVICE_QUERY, (P.DEVICE_INFO, P.ERR))
        for k in ("repeat", "path_hash"):       # older firmware does not say it
            self.info.pop(k, None)
        if d[0] == P.DEVICE_INFO:
            self.info.update(P.device_info(d))

    async def _read_extra(self):
        x = {}
        d = await self._request(P.GET_AUTO_ADD, (P.AUTO_ADD, P.ERR))
        if d[0] == P.AUTO_ADD and len(d) >= 3:
            x["add"] = d[1], d[2]
        d = await self._request(P.GET_VARS, (P.CUSTOM_VARS, P.ERR))
        if d[0] == P.CUSTOM_VARS:
            x["vars"] = P.custom_vars(d)
        self.extra = x

    async def load_settings(self):
        """Reads everything node_settings shows again; LinkError if the node does not answer."""
        await self._read_self()
        await self._read_device()
        d = await self._request(P.GET_SCOPE, (P.FLOOD_SCOPE, P.ERR))
        if d[0] == P.FLOOD_SCOPE:
            self.scope = P.scope(d)
        await self._read_extra()
        self.changed()

    async def _heartbeat(self):
        d = await self._request(P.GET_BATTERY, (P.BATTERY, P.ERR))
        if d[0] == P.BATTERY:
            b = P.battery(d)
            if b != self.battery:
                self.battery = b
                self.changed()

    async def read_stats(self):
        """Statistics of the radio. -> False = the firmware does not know them"""
        new = {}
        for part in (P.CORE, P.AIR, P.PACKETS):
            d = await self._request(P.get_stats(part), (P.STATS, P.ERR))
            if d[0] == P.ERR:
                self.stats = {}
                return False
            new.update(P.stats(d))
        new["at"] = int(ntp_clock.unix_time())
        new["tele"] = self.stats.get("tele") or []
        self.stats = new
        if self.link:                           # the node answers with a notification, see _push
            await self.link.push_out(P.OWN_TELEMETRY)
        self.changed()
        return True

    def _keep_trend(self):
        s, slot = self.stats, int(ntp_clock.unix_time()) // STATS_S
        if "noise" not in s or slot == self._slot:
            return
        if self._slot is not None:              # nothing was read for a while: gap
            self.trend += [None] * max(0, min(TREND, slot - self._slot - 1))
        old, self._slot = self._air if self.trend else None, slot
        self._air = s.get("uptime", 0), s["air"] + s["rx_air"]
        busy = None
        if old and self._air[0] > old[0] and self._air[1] >= old[1]:       # otherwise the node was started again
            busy = min(100, round((self._air[1] - old[1]) * 100 / (self._air[0] - old[0]), 1))
        self.trend.append([s["noise"], busy])
        del self.trend[:-TREND]

    async def _read_wifi(self):
        self.wifi = {}
        if self.info.get("version", 0) < P.CLI_MIN_VERSION:
            return
        for k in ("status", "ssid", "ip"):
            d = await self._request(P.cli("get wifi." + k), (P.CLI_REPLY, P.ERR))
            t = clean(decode(d[1:])) if d[0] == P.CLI_REPLY else ""
            if not t.startswith(">"):
                break                           # firmware without WiFi
            self.wifi[k] = t[1:].strip()

    async def _load_channels(self):
        found = {}
        for idx in range(self.info.get("max_channels") or 40):
            d = await self._request(P.get_channel(idx), (P.CHANNEL_INFO, P.ERR))
            if d[0] == P.ERR:
                break
            _i, name, key = P.channel_info(d)
            if name:
                found[idx] = {"name": name, "key": key, "chat": mesh_store.channel_chat(name, key)}
        if found != self.channels:
            self.channels = found
            self.changed()

    async def _load_contacts(self, only_changes=False):
        # One second of overlap: another contact may have changed in the same second
        since = max(0, self._lastmod - 1) if only_changes else 0
        got = {}

        def item(frame):
            if frame[0] == P.CONTACT:
                c = P.contact(frame)
                got[c["key"]] = c

        d = await self._request(P.get_contacts(since), (P.CONTACTS_END, P.ERR), item=item)
        if d[0] != P.CONTACTS_END:
            return
        last = P._u32(d, 1) if len(d) >= 5 else 0
        if since:
            self._lastmod = max(self._lastmod, last)
            new = {k: c for k, c in got.items() if self.contacts.get(k) != c}
            if not new:
                return
            self.contacts.update(new)
        else:
            self._lastmod = last
            if got == self.contacts:
                return
            self.contacts = new = got
        self._contacts_new(new)

    def _contacts_new(self, new):
        for key, c in new.items():
            short, full = "d-" + key[:12], "d-" + key
            if short in self.store.chats:
                self.store.rename(short, full)
            if full in self.store.chats and c["name"]:
                self.store.set_name(full, c["name"])
        self.contacts_ver += 1
        self.changed()

    async def _fetch(self):
        self._waiting = False
        while True:
            d = await self._request(P.GET_MSG, P.MESSAGES + (P.CHANNEL_DATA, P.NO_MORE, P.ERR))
            if d[0] in (P.NO_MORE, P.ERR):
                return

    # ---- what the node reports --------------------------------------
    def _push(self, d):
        code = d[0]
        if code in P.MESSAGES:
            self._received(P.message(d))
        elif code == P.P_WAITING:
            self._waiting = True
        elif code == P.P_RADIO:
            self._radio = True
            if self._echoes:
                self._heard(P.radio_packet(d))
        elif code == P.P_ACK:
            c, ms = P.ack(d)
            self._acks.append((c, ms))
            del self._acks[:-8]
            self._check_acks()
        elif code in (P.P_ADVERT, P.P_PATH, P.P_NEW_CONTACT):
            self._contacts_changed = True
        elif code == P.P_DELETED:               # the node made room for a new contact
            self._forget(P.hexs(d[1:33]))
        elif code == P.P_FULL:                  # comes with every advert that could not be added
            if not self.full:
                self.full = True
                self.note("The contact list of the node is full, new contacts are not added")
        elif code == P.P_CONTROL:
            self._answered(P.found(d))
        elif code == P.P_TELEMETRY and P.hexs(d[2:8]) == self.info.get("key", "")[:12]:
            raw = {}
            tele = P.telemetry(d[8:], raw)
            # without satellites the node reports the stored position, but no altitude
            fix = self._fix or P.LPP_GPS in raw and raw[P.LPP_GPS][2] != 0
            if tele != self.stats.get("tele") or fix != self._fix:
                self.stats["tele"], self._fix = tele, fix
                self.changed()
        elif code in (P.P_LOGIN_OK, P.P_LOGIN_FAIL, P.P_STATUS, P.P_TELEMETRY):
            self.repeaters.push(d)
        elif code == P.P_TRACE:
            t = P.trace_data(d)
            if self._trace and self._trace[0] == t[0]:
                self._trace = (t[0], t)

    def _time_of(self, sent):
        """Live messages get the time of arrival, because the clocks of other nodes are often wrong. For messages
        the node had kept, the sender's time is the better guess, if it is plausible."""
        now = int(ntp_clock.unix_time())
        if (self._buffered and now - self.days * 86400 < sent < now) or (not ntp_clock.is_synced() and sent > 1767225600):
            return sent
        return now

    def _received(self, m):
        if m is None:
            return
        sender = ""
        if "channel" in m:
            ch = self.channels.get(m["channel"])
            if ch is None:
                self.note("Message in an unknown channel (slot {})".format(m["channel"]))
                return
            cid, kind = ch["chat"], "channel"
        else:
            c = self.contact_of("d-" + m["key"])
            if "cli" in m and c and c["type"] in repeater.MANAGED:        # no message, belongs into the console
                self.repeaters.reply(c["key"], m["cli"])
                return
            cid, kind = "d-" + (c["key"] if c else m["key"]), "dm"
            if c is None:                       # removed contact we already have a conversation with?
                for k in self.store.chats:
                    if k.startswith(cid):
                        cid = k
            if c:
                self.store.set_name(cid, c["name"])
            sender = self.chat_name(cid)
            if m.get("author"):                 # message of a room: who wrote it
                for k, x in self.contacts.items():
                    if k.startswith(m["author"]):
                        sender = x["name"]
        me = mentions(m["text"], (self.info.get("name", ""),) + self.names) if kind == "channel" else False
        self.store.add(cid, {"ts": self._time_of(m["sent"]), "own": False, "from": sender, "text": m["text"], "status": "",
                             "note": "", "snr": m["snr"], "hops": m["hops"], "mention": me})
        if self.on_alert and not self._buffered:
            self.on_alert("mention" if me else kind)
        self.changed()

    def _check_acks(self):
        if not self._open:
            return
        now, rest, hit = ticks_ms(), [], False
        for e in self._open:
            code, cid, msg, deadline, route = e
            for c, ms in self._acks:
                if c == code:
                    self.store.set_status(cid, msg, "delivered", route + (", {} ms".format(ms) if ms is not None else ""))
                    hit = True
                    break
            else:
                if ticks_diff(deadline, now) <= 0:
                    self.store.set_status(cid, msg, "unconfirmed", "no confirmation")
                    hit = True
                else:
                    rest.append(e)
        if hit:
            self._open = rest
            self.changed()

    def _give_up_waiting(self):
        for _code, cid, msg, _t, _r in self._open:
            self.store.set_status(cid, msg, "unconfirmed", "no confirmation")
        self._open = []
        self._acks = []

    # Repeaters that pass on an own message are heard by the node like any other packet. This finds those in reach of the node
    # and the ones before them on the way; what happens further away stays unknown.
    def _listen(self, cid, msg, ts, key=None, contact=None):
        """key: of the channel, or contact: the recipient"""
        e = {"chat": cid, "msg": msg, "ts": ts, "key": key, "end": ticks_add(ticks_ms(), ECHO_S * 1000), "names": set(), "content": None, "head": b"",
             "hops": 0, "size": P.sealed_size(5 + len(msg["text"].encode()))}
        if contact:
            e["head"], e["hops"] = P.unhex(contact["key"][:2] + self.info["key"][:2]), contact["hops"] or 0
        self._echoes.append(e)
        return e

    def _heard(self, p):
        if p is None:
            return
        kind, flood, way, content = p
        for e in reversed(self._echoes):        # a direct message cannot be read here: the latest that fits
            if e["content"] is None:
                if e["key"]:
                    if kind != 5 or not P.is_channel_text(content, e["key"], e["ts"], e["msg"]["text"]):
                        continue
                elif kind != 2 or content[:2] != e["head"] or len(content) != 4 + e["size"]:
                    continue
                e["content"] = content
            elif e["content"] != content:
                continue
            if flood:
                e["names"].update(way)
                n = len(e["names"])
            else:
                n = e["hops"] - len(way)
            if n > (e["msg"].get("reps") or 0):
                e["msg"]["reps"] = n
                self.changed()
            return

    def _check_echoes(self, all_=False):
        now = ticks_ms()
        for e in [e for e in self._echoes if all_ or ticks_diff(e["end"], now) <= 0]:
            self._echoes.remove(e)
            m = e["msg"]
            # "none" only if it is certain: long messages do not fit into the report of the node
            if not all_ and e["key"] and self._radio and m.get("reps") is None and P.cryptolib and \
                    P.sealed_size(7 + len((self.info.get("name", "") + m["text"]).encode())) <= P.MAX_RADIO:
                m["reps"] = 0
                self.changed()
            if m.get("reps") is not None:
                self.store.set_reps(e["chat"], m)

    def _forget(self, key):
        if self.contacts.pop(key, None) is not None:
            self.full = False
            self.contacts_ver += 1
            self.changed()

    async def _request(self, data, want, timeout_ms=5000, item=None):
        link = self.link
        if link is None:
            raise LinkError("not connected to the node")
        return await link.request(data, want, timeout_ms, item)

    # ---- actions ----------------------------------------------------
    async def _command(self, data, want=(P.OK, P.ERR), timeout_ms=5000):
        """-> answer; an error answer raises LinkError with a readable text"""
        d = await self._request(data, want, timeout_ms)
        if d[0] == P.ERR:
            raise LinkError(P.ERRORS.get(d[1] if len(d) > 1 else 0, "refused by the node"))
        return d

    async def _do(self, text, data):
        try:
            await self._command(data)
        except LinkError as e:
            return False, str(e)
        return True, text

    async def send(self, chat_id, text, again=False):
        """again: the text is that of an earlier message, with the position of that time"""
        text = clean(text)
        if not text:
            return False, "The message is empty"
        why = self.can_write(chat_id)
        if why:
            return False, why
        if len(text.encode()) > self.max_bytes(chat_id, again):
            return False, "The message is too long"
        if not again:
            text += self.place(chat_id)
        dm = mesh_store.is_dm(chat_id)
        ts = self._stamp()
        if dm:
            c = self.contact_of(chat_id)
            chat_id = "d-" + c["key"]
            self.store.set_name(chat_id, c["name"])
        msg = self.store.add(chat_id, {"ts": ts, "own": True, "from": "", "text": text, "status": "pending" if dm else "",
                                       "note": "", "snr": None, "hops": None, "mention": False})
        self.changed()
        slot = self.slot_of(chat_id)
        # before sending: the first repeater may be faster than the answer of the node
        echo = self._listen(chat_id, msg, ts, contact=c) if dm else self._listen(chat_id, msg, ts, self.channels[slot]["key"])
        try:
            if dm:
                d = await self._command(P.send_dm(c["key"], text, ts), (P.MSG_SENT, P.ERR))
                _flood, code, wait = P.msg_sent(d)
                h = c["hops"]
                route = "flood" if h is None else "direct" if h == 0 else "{} hop{}".format(h, "" if h == 1 else "s")
                self._open.append((code, chat_id, msg, ticks_add(ticks_ms(), int(wait * 1.2) if wait else 8000), route))
                self._check_acks()              # the confirmation may have been faster
            else:
                await self._command(P.send_channel(slot, text, ts))
        except LinkError as e:
            if echo in self._echoes:
                self._echoes.remove(echo)
            self.store.set_status(chat_id, msg, "failed", str(e))
            self.changed()
            return False, "Not sent: {}".format(e)
        return True, "Sent"

    async def resend(self, chat_id, msg_id):
        """Sends an own message once more; it moves to the end instead of appearing twice."""
        m = self.store.find(chat_id, msg_id)
        if m is None or not m["own"] or m["status"] not in ("failed", "unconfirmed"):
            return False, "This message cannot be sent again"
        why = self.can_write(chat_id)
        if why:
            return False, why
        self.store.remove(chat_id, m)
        return await self.send(chat_id, m["text"], True)

    def read(self, chat_id):
        if self.store.mark_read(chat_id):
            self.changed()

    def read_all(self):
        for cid in list(self.store.chats):
            self.store.mark_read(cid)
        self.changed()

    def delete_chat(self, chat_id):
        self.store.delete(chat_id)
        self.changed()
        return True, "Conversation deleted"

    def channel_link(self, chat_id):
        """Link that lets others join the channel (contains its key), "" = no such channel."""
        slot = self.slot_of(chat_id)
        return P.channel_link(self.channels[slot]["name"], self.channels[slot]["key"]) if slot is not None else ""

    async def create_channel(self, name, key_hex="", private=False):
        """Without a key it is derived from the name (public by nature); "Public" is the world-wide channel.
        private: with a random key. -> (ok, text); created is the id of the new chat."""
        self.created = None
        name = clean(name)
        if not name or len(name.encode()) > 31:
            return False, "The name must have 1 to 31 characters"
        key = None
        key_hex = new_key() if private else "".join(ch for ch in key_hex if ch not in " -:")
        if name.lstrip("#").lower() == "public" and not key_hex:
            key = P.PUBLIC_KEY
            name = "Public"
        elif key_hex:
            try:
                key = P.unhex(key_hex)
            except ValueError:
                key = b""
            if len(key) != 16:
                return False, "The key must have 32 characters (0-9, a-f)"
            if name.startswith("#") and key != P.name_key(name):
                return False, "Names with # always use the key derived from the name"
        else:
            key = P.name_key(name)
        if any(c["key"] == key for c in self.channels.values()):
            return False, "The public channel already exists" if key == P.PUBLIC_KEY else "This channel already exists"
        try:
            for idx in range(self.info.get("max_channels") or 40):      # ask the node: the list may be out of date
                d = await self._command(P.get_channel(idx), (P.CHANNEL_INFO, P.ERR))
                if not P.channel_info(d)[1]:
                    break
            else:
                return False, "All channel slots of the node are in use"
            await self._command(P.set_channel(idx, name, key))
            await self._load_channels()
            self.created = (self.channels.get(idx) or {}).get("chat")
        except LinkError as e:
            return False, str(e)
        return True, "Channel created"

    async def delete_channel(self, idx):
        c = self.channels.get(idx)
        if c is None:
            return False, "The channel does not exist any more"
        try:
            now = P.channel_info(await self._command(P.get_channel(idx), (P.CHANNEL_INFO, P.ERR)))
            if (now[1], now[2]) != (c["name"], c["key"]):
                await self._load_channels()
                return False, "The channel has changed on the node, please check again"
            await self._command(P.set_channel(idx, ""))
            self.store.delete(c["chat"])
            await self._load_channels()
        except LinkError as e:
            return False, str(e)
        return True, "Channel deleted"

    def own_link(self):
        """Link that lets others add this node as a contact, "" = the node is not known yet."""
        return P.contact_link(self.info.get("name") or self.info["key"][:12], self.info["key"]) if self.info.get("key") else ""

    async def add_contact(self, kind, name, key):
        """kind: type, key: 64 characters. An existing contact stays as it is (adding it again would delete its route)."""
        if key == self.info.get("key"):
            return False, "This is your own node"
        try:
            c = None
            if key not in self.contacts:                        # the node may have learned it meanwhile
                d = await self._request(P.get_contact(key), (P.CONTACT, P.ERR))
                if d[0] == P.CONTACT:
                    c = P.contact(d)
            if key in self.contacts or c:
                r = False, "This contact already exists"
            else:
                await self._command(P.add_contact(key, kind, name))
                c = {"key": key, "type": kind, "hops": None, "name": name, "seen": 0, "pos": None, "mod": 0, "flags": 0, "path": []}
                r = True, "Contact added"
        except LinkError as e:
            return False, str(e)
        if c:
            self.contacts[key] = c
            self._contacts_changed = True
            self._contacts_new({key: c})
        return r

    async def remove_contact(self, key):
        r = await self._do("Contact deleted", P.remove_contact(key))
        if r[0]:
            self._forget(key)
        return r

    async def set_favourite(self, key, on):
        """Favourites come first here, and the node keeps them when it makes room for new contacts."""
        try:                                    # read it again: the flags also contain permissions, the phone app may have changed them
            d = await self._command(P.get_contact(key), (P.CONTACT, P.ERR))
            if len(d) < 144:
                return False, "not supported by this firmware"
            flags = d[34] | P.FAVOURITE if on else d[34] & ~P.FAVOURITE
            if flags != d[34]:
                await self._command(P.set_flags(d, flags))
        except LinkError as e:
            return False, str(e)
        if key in self.contacts:
            self.contacts[key]["flags"] = flags
            self._contacts_changed = True
            self.contacts_ver += 1
            self.changed()
        return True, "Added to the favourites" if on else "Removed from the favourites"

    def _answered(self, f):
        n = self.near
        if f is None or not n["busy"] or f[0] != n["tag"] or f[1] == self.info.get("key"):
            return
        old = n["list"].get(f[1])
        if old is None or f[3] > old[1]:
            n["list"][f[1]] = f[2:]
            self.changed()

    def near_list(self):
        """Result of the search, the best signal first: [(key, name, type, SNR here, dBm here, SNR there)]"""
        out = [(k, (self.contacts.get(k) or {}).get("name") or k[:12]) + v for k, v in self.near["list"].items()]
        out.sort(key=lambda x: -x[3])
        return out

    async def discover(self):
        """Which repeaters, rooms and sensors are in direct reach?"""
        if self.near["busy"]:
            return False, "The search is already running"
        n = self.near = {"busy": True, "at": int(ntp_clock.unix_time()), "tag": int.from_bytes(os.urandom(4), "little") or 1, "list": {}}
        self.changed()
        try:
            await self._command(P.discover(n["tag"]))
            end = ticks_add(ticks_ms(), NEAR_MS)
            while ticks_diff(end, ticks_ms()) > 0:
                if self.link is None:
                    return False, "connection lost"
                await hal.sleep_ms(100)
        except LinkError as e:
            return False, str(e)
        finally:
            n["busy"] = False
            self.changed()
        return (True, "Search finished") if n["list"] else (False, "Nobody has answered. A repeater answers at most four times in two minutes.")

    async def reset_path(self, key):
        r = await self._do("Route reset, the next message searches a new one", P.reset_path(key))
        if r[0] and key in self.contacts:
            self.contacts[key].update(hops=None, path=[])
            self._contacts_changed = True
            self.contacts_ver += 1
            self.changed()
        return r

    async def set_name(self, name):
        name = clean(name)
        if not name or len(name.encode()) > 31:
            return False, "The name must have 1 to 31 characters"
        return await self._setting("Name changed", P.set_name(name))

    async def set_tx_power(self, dbm):
        top = self.info.get("max_tx_power") or 22
        if not -9 <= dbm <= top:
            return False, "TX power must be between -9 and {} dBm".format(top)
        return await self._setting("TX power changed", P.set_tx_power(dbm))

    async def _setting(self, text, data):
        r = await self._do(text, data)
        if r[0]:
            try:
                await self._read_self()
            except LinkError:
                pass
        return r

    async def set_scope(self, name):
        name = clean(name).lstrip("#")
        if len(name.encode()) > 30:
            return False, "The name must have 1 to 31 characters"
        r = await self._do("Region changed" if name else "Region switched off", P.set_scope(name))
        if r[0]:
            self.scope = name
            self.changed()
        return r

    async def advert(self, flood):
        return await self._do("Advert sent to the whole network" if flood else "Advert sent to the neighbours", P.advert(flood))

    async def trace(self):
        """How many repeaters pass on what we send."""
        if self._trace:
            return False, "A trace is already running"
        tag = int.from_bytes(os.urandom(4), "little") or 1
        self._trace = (tag, None)
        try:
            d = await self._command(P.trace(tag, 0), (P.MSG_SENT, P.ERR))
            end = ticks_add(ticks_ms(), int(P.msg_sent(d)[2] * 1.5) or 12000)
            while self._trace[1] is None and ticks_diff(end, ticks_ms()) > 0 and self.link:
                await hal.sleep_ms(100)
            res = self._trace[1]
        except LinkError as e:
            return False, str(e)
        finally:
            self._trace = None
        if res is None:
            text = "Trace: no repeater answered"
        elif not res[1]:
            text = "Trace: passed on by no repeater"
        else:
            text = "Trace: {}".format(", ".join("{} (SNR {})".format(*p) for p in res[1]))
        self.note(text)
        return res is not None, text

    async def rescan(self):
        if self.link is None:
            self.reconnect()
            return True, "Connecting again"
        try:
            await self._load_channels()
            await self._load_contacts()
        except LinkError as e:
            return False, str(e)
        return True, "Channels and contacts loaded"

    async def reboot(self):
        if self.link is None:
            return False, "not connected to the node"
        try:
            await self.link.push_out(P.REBOOT)
        except LinkError as e:
            return False, str(e)
        return True, "The node restarts, the connection comes back by itself"

    async def cli(self, command):
        """Command line of the node (firmware 1.18 or later). -> (ok, answer)"""
        command = clean(command)
        if not command or len(command.encode()) > P.MAX_CLI:
            return False, "The command is empty or too long"
        if self.info.get("version", 0) < P.CLI_MIN_VERSION:
            return False, "not supported by this firmware"
        try:
            d = await self._command(P.cli(command), (P.CLI_REPLY, P.ERR))
        except Timeout as e:
            if command in ("reboot", "poweroff", "shutdown"):
                return True, "Sent"             # gone before it could answer
            return False, str(e)
        except LinkError as e:
            return False, str(e)
        text = P.lines(d[1:])
        if command.startswith("set "):          # name, radio and power may have changed
            try:
                await self._read_self()
            except LinkError:
                pass
        return True, text or "(empty answer)"

    # ---- saving -----------------------------------------------------
    async def keep(self):
        """Task: saves the messages and clears up."""
        while not self.loaded:
            await hal.sleep_ms(200)
        day = None
        while True:
            await hal.sleep_ms(1000)
            if self.store.due():
                self.store.flush()
            today = int(ntp_clock.unix_time()) // 86400
            if ntp_clock.is_synced() and today != day:
                day = today
                self.store.prune((today - self.days) * 86400)
            if self.store.needs_compact():
                await self.store.compact()
