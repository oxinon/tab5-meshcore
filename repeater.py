"""
Requests to other devices by radio: login, status, command line of repeaters, rooms and sensors; measured values of any contact.
One request at a time, because the node only waits for one answer.

A repeater does not answer at all to a wrong password. It remembers an administrator who has logged in once, so the password is
never stored here: later an empty one is enough. Sessions and the text of the console are only kept in memory.
"""

import struct

import hal
import mesh_proto as P
import ntp_clock
from hal import ticks_add, ticks_diff, ticks_ms
from mesh_link import LinkError
from mesh_text import clean

LOG = 40                                        # entries of the console per repeater
MIN_MS, MAX_MS = 12000, 60000                   # waiting for an answer
MANAGED = (P.REPEATER, P.ROOM, P.SENSOR)         # types that have a login
MAX_PASSWORD = 15                               # bytes, limit of the firmware
SILENT = ("reboot", "clkreboot", "poweroff", "shutdown", "start ota")       # no answer to be expected
RISKY = SILENT + ("erase", "password", "set radio", "set freq", "set tx", "set prv.key", "set repeat", "tempradio", "setperm", "region", "set guest.password",
                  "set ro.password")


def _is(command, words):
    c = command.lower()
    return any([c == w or c.startswith(w + " ") for w in words])


def risky(command):
    """Can cut off the repeater or lock somebody out: ask before sending."""
    return _is(command.strip(), RISKY)


def _hidden(command):
    """The command as it is shown in the console, without passwords and keys."""
    for w in ("password", "set guest.password", "set ro.password", "set prv.key"):
        if command.lower().startswith(w + " "):
            return command[:len(w)] + " ****"
    return command


def duration(s):
    d, h, m = s // 86400, s // 3600 % 24, s // 60 % 60
    return "{} d {} h".format(d, h) if d else "{} h {} min".format(h, m) if h else "{} min".format(m)


def status_rows(s, room=False):
    """[(label, value)] for the display and the browser"""
    volt = s["battery"] / 1000
    up = max(1, s["uptime"])
    rows = [("Battery", "{:.2f} V".format(volt) if volt else "-"), ("Running for", duration(s["uptime"])),
            ("Noise floor", "{} dBm".format(s["noise"])), ("Last signal", "{} dBm, SNR {:g}".format(s["rssi"], s["snr"])),
            ("Send queue", str(s["queue"])), ("Airtime sent", "{} ({:.1f} %)".format(duration(s["air"]), s["air"] * 100 / up)),
            ("Airtime received", "{} ({:.1f} %)".format(duration(s["rx_air"]), s["rx_air"] * 100 / up)),
            ("Packets sent", "{} ({} flood, {} direct)".format(s["sent"], s["sent_flood"], s["sent_direct"])),
            ("Packets received", "{} ({} flood, {} direct)".format(s["recv"], s["recv_flood"], s["recv_direct"])),
            ("Duplicates", "{} flood, {} direct".format(s["dup_flood"], s["dup_direct"])), ("Receive errors", str(s["rx_errors"]))]
    if room:
        rows[6], rows[10] = ("Messages posted", str(s["posts"])), ("Messages passed on", str(s["pushed"]))
    return rows


def own_rows(s):
    """The same for the statistics of the own node (Mesh.stats)"""
    up = max(1, s.get("uptime", 0))
    rows = []
    if "noise" in s:
        rows += [("Noise floor", "{} dBm".format(s["noise"])), ("Last signal", "{} dBm, SNR {:g}".format(s["rssi"], s["snr"])),
                 ("Airtime sent", "{} ({:.1f} %)".format(duration(s["air"]), s["air"] * 100 / up)),
                 ("Airtime received", "{} ({:.1f} %)".format(duration(s["rx_air"]), s["rx_air"] * 100 / up))]
    if "recv" in s:
        rows += [("Packets sent", "{} ({} flood, {} direct)".format(s["sent"], s["sent_flood"], s["sent_direct"])),
                 ("Packets received", "{} ({} flood, {} direct)".format(s["recv"], s["recv_flood"], s["recv_direct"])), ("Receive errors", str(s["rx_errors"]))]
    if "uptime" in s:
        rows += [("Send queue", str(s["queue"])), ("Running for", duration(s["uptime"]))]
    return rows


class Repeaters:
    def __init__(self, mesh):
        self.mesh = mesh
        self.sessions = {}
        self._want = None                       # (kind, first 12 characters of the key) of the request in flight
        self._got = None

    def session(self, key):
        """role: "" = not logged in | guest | read | write | admin; text/ok: result of the last action; tele: measured values"""
        s = self.sessions.get(key)
        if s is None:
            s = self.sessions[key] = {"role": "", "status": None, "at": 0, "log": [], "busy": "", "text": "", "ok": True, "last": "", "tele": None, "tele_at": 0}
        return s

    def kind(self, key):
        return (self.mesh.contacts.get(key) or {}).get("type")

    def managed(self, key):
        return self.kind(key) in MANAGED

    def rows(self, key):
        """Rows of the last status, [] = none yet"""
        s = self.session(key)
        return status_rows(s["status"], self.kind(key) == P.ROOM) if s["status"] else []

    # ---- answers ----------------------------------------------------
    def push(self, d):
        """Notification of the node: result of a login, a status or measured values."""
        kind = {P.P_STATUS: "status", P.P_TELEMETRY: "tele"}.get(d[0], "login")
        if self._want == (kind, P.hexs(d[2:8])):
            self._want = None
            self._got = bytes(d)

    def reply(self, key, text):
        """Answer to a command; also one that comes too late is shown."""
        s = self.session(key)
        if _is(s["last"], ("neighbors",)):
            text = "\n".join([self._neighbour(x) for x in text.split("\n")])
        self._log(s, "<", text or "(empty answer)")
        if self._want == ("cli", key[:12]):
            self._want = None
            self._got = b"\x01"
        self.mesh.changed()

    def _neighbour(self, line):
        """"A2B3C4D5:120:22" -> name, age, SNR"""
        p = line.split(":")
        try:
            key, age, snr = p[0].lower(), int(p[1]), int(p[2]) / 4
        except (ValueError, IndexError):
            return line
        for k, c in self.mesh.contacts.items():
            if k.startswith(key):
                key = c["name"] or key
                break
        return "{}: {} ago, SNR {:g}".format(key, duration(age) if age >= 60 else "{} s".format(age), snr)

    def _log(self, s, kind, text):
        s["log"].append((ntp_clock.unix_time(), kind, text))
        del s["log"][:-LOG]

    # ---- requests ---------------------------------------------------
    async def _ask(self, key, kind, data, wait=True):
        """Sends a request and waits for the answer by radio. -> answer, None = none came; LinkError"""
        self._got, self._want = None, (kind, key[:12])
        try:
            d = await self.mesh._command(data, (P.MSG_SENT, P.ERR))
            if not wait:
                return None
            end = ticks_add(ticks_ms(), max(MIN_MS, min(MAX_MS, P.msg_sent(d)[2] * 2 + 3000)))
            while self._got is None and ticks_diff(end, ticks_ms()) > 0:
                if self.mesh.link is None:
                    raise LinkError("connection lost")
                await hal.sleep_ms(50)
            return self._got
        finally:
            self._want = None

    async def _action(self, key, name, coro):
        """Runs one request; its result is kept in the session, because the answer can take a minute."""
        if not (self.managed(key) or name == "tele" and key in self.mesh.contacts):
            coro.close()
            return False, "This contact has no login"
        s = self.session(key)
        if any([x["busy"] for x in self.sessions.values()]):
            coro.close()
            return False, "Please wait for the last answer"
        s.update(busy=name, text="")
        self.mesh.changed()
        try:
            r = await coro
        except LinkError as e:
            r = False, str(e)
        finally:
            s["busy"] = ""
            self.mesh.changed()
        s["ok"], s["text"] = r
        return r

    async def login(self, key, password=""):
        return await self._action(key, "login", self._login(key, password))

    async def status(self, key):
        return await self._action(key, "status", self._status(key))

    async def telemetry(self, key):
        return await self._action(key, "tele", self._telemetry(key))

    async def command(self, key, text):
        text = clean(text)
        if not text or len(text.encode()) > P.MAX_TEXT:
            return False, "The command is empty or too long"
        return await self._action(key, "cli", self._command(key, text))

    async def _login(self, key, password):
        if len(password.encode()) > MAX_PASSWORD:
            return False, "The password has at most 15 characters"
        s = self.session(key)
        d = await self._ask(key, "login", P.login(key, password))
        if d is None or d[0] != P.P_LOGIN_OK:
            s["role"] = ""
            return False, "No answer: wrong password, or out of reach"
        s["role"] = P.login_role(d)
        if self.kind(key) == P.ROOM and s["role"] != "admin":
            return True, "Logged in" if s["role"] == "write" else "Logged in, but you can only read here"
        if s["role"] != "admin":
            return True, "Logged in as a guest, without the command line"
        return True, "Logged in"

    async def _status(self, key):
        d = await self._ask(key, "status", P.status_request(key))
        if d is None:
            return False, "No answer by radio"
        st = P.repeater_status(d)
        if st is None:
            return False, "The answer could not be read"
        s = self.session(key)
        s["status"], s["at"] = st, int(ntp_clock.unix_time())
        return True, "Status received"

    async def _telemetry(self, key):
        d = await self._ask(key, "tele", P.telemetry_request(key))
        s = self.session(key)
        if d is None:
            return False, "No answer: log in first, or out of reach" if self.managed(key) and not s["role"] else "No answer: out of reach, or not allowed there"
        s["tele"], s["tele_at"] = P.telemetry(d[8:]), int(ntp_clock.unix_time())
        return True, "Values received" if s["tele"] else "The answer contains no values"

    async def _command(self, key, text):
        s = self.session(key)
        if s["role"] != "admin":
            return False, "Log in as administrator first"
        s["last"] = text
        self._log(s, ">", _hidden(text))
        self.mesh.changed()
        silent = _is(text, SILENT)
        if await self._ask(key, "cli", P.send_command(key, text), wait=not silent) is None:
            if silent:
                return True, "Sent, there is no answer to this command"
            self._log(s, "!", "no answer")
            return False, "No answer by radio"
        return True, ""
