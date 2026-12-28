"""
Messages of all chats, in memory and in the file messages.jsonl (one JSON object per line).

Changes are only appended, at most every FLUSH_S seconds, so that a message costs one short write to the flash. When the
file contains too much that is out of date, compact() writes it again: the last PER_CHAT messages of each chat, TOTAL
altogether, nothing older than the configured number of days. The file is not encrypted.

Chat ids: "c-" + hash of name and key of a channel (the slot may be reused for another channel),
"d-" + public key of a contact (64 characters, only the first 12 while the sender is unknown).
"""

import hashlib
import json
import os

import hal
import perf
from binascii import hexlify

PER_CHAT = 100
TOTAL = 1000
FLUSH_S = 5
MAX_DEAD = 400                  # outdated lines before the file is written again
STATUS = ("", "pending", "delivered", "unconfirmed", "failed")


def channel_chat(name, key):
    return "c-" + hexlify(hashlib.sha256(name.encode() + b"\0" + key).digest()[:12]).decode()


def is_dm(chat_id):
    return chat_id.startswith("d-")


class Store:
    def __init__(self, path):
        self.path = path
        self.chats = {}         # id -> {"id", "name", "msgs", "read", "unread", "mention"}
        self.next_id = 1
        self.pending = []       # lines that are not in the file yet
        self.since = None       # ticks of the oldest of them
        self.lines = 0          # lines in the file
        self.torn = False       # the last line is incomplete (power failure)
        self.error = ""

    def chat(self, chat_id, name=""):
        c = self.chats.get(chat_id)
        if c is None:
            c = self.chats[chat_id] = {"id": chat_id, "name": name, "msgs": [], "read": 0, "unread": 0, "mention": False}
        return c

    # ---- changes ----------------------------------------------------
    def _write(self, rec):
        self.pending.append(json.dumps(rec))
        if self.since is None:
            self.since = hal.ticks_ms()

    def add(self, chat_id, msg):
        """msg: ts, own, from, text, status, note, hops, snr, mention; later perhaps reps: repeaters that passed it on"""
        c = self.chat(chat_id)
        msg["id"] = self.next_id
        self.next_id += 1
        c["msgs"].append(msg)
        if len(c["msgs"]) > PER_CHAT:
            del c["msgs"][0]
        if not msg["own"]:
            c["unread"] += 1
            c["mention"] = c["mention"] or bool(msg.get("mention"))
        self._write(self._record(chat_id, msg))
        return msg

    def find(self, chat_id, msg_id):
        for m in (self.chats.get(chat_id) or {}).get("msgs", ()):
            if m["id"] == msg_id:
                return m
        return None

    def set_status(self, chat_id, msg, status, note=""):
        msg["status"], msg["note"] = status, note
        if status != "pending":
            self._write({"u": msg["id"], "c": chat_id, "s": status, "n": note})

    def set_reps(self, chat_id, msg):
        """Saves the number of repeaters (msg["reps"]), once at the end of the counting."""
        self._write({"e": msg["reps"], "c": chat_id, "u": msg["id"]})

    def remove(self, chat_id, msg):
        c = self.chats.get(chat_id)
        if c and msg in c["msgs"]:
            c["msgs"].remove(msg)
            self._write({"d": msg["id"], "c": chat_id})

    def mark_read(self, chat_id):
        c = self.chats.get(chat_id)
        if not c or not c["unread"]:
            return False
        c["read"], c["unread"], c["mention"] = self.next_id - 1, 0, False
        self._write({"r": c["read"], "c": chat_id})
        return True

    def set_name(self, chat_id, name):
        c = self.chat(chat_id)
        if name and c["name"] != name:
            c["name"] = name
            self._write({"N": name, "c": chat_id})

    def delete(self, chat_id):
        if self.chats.pop(chat_id, None) is not None:
            self._write({"D": 1, "c": chat_id})

    def rename(self, old, new):
        """An unknown sender has become known: move the messages to the full key."""
        a = self.chats.get(old)
        if a is None:
            return
        self._write({"R": new, "c": old})
        self._rename(old, new)

    def _rename(self, old, new):
        a = self.chats.pop(old, None)
        if a is None:
            return
        b = self.chat(new, a["name"])
        b["msgs"] = sorted(a["msgs"] + b["msgs"], key=lambda m: m["id"])[-PER_CHAT:]
        b["unread"] += a["unread"]
        b["mention"] = b["mention"] or a["mention"]
        b["read"] = min(a["read"], b["read"]) if b["unread"] else max(a["read"], b["read"])

    # ---- file -------------------------------------------------------
    @staticmethod
    def _record(chat_id, m):
        r = {"i": m["id"], "c": chat_id, "t": int(m["ts"]), "x": m["text"]}
        for k, short in (("from", "f"), ("status", "s"), ("note", "n"), ("snr", "q"), ("hops", "h"), ("reps", "e")):
            if m.get(k) not in (None, ""):
                r[short] = m[k]
        if m["own"]:
            r["o"] = 1
        if m.get("mention"):
            r["m"] = 1
        return r

    def _apply(self, r):
        cid = r["c"]
        if "i" in r:
            c = self.chat(cid)
            c["msgs"].append({"id": r["i"], "ts": r["t"], "own": bool(r.get("o")), "from": r.get("f", ""), "text": r["x"],
                              "status": r.get("s", ""), "note": r.get("n", ""), "snr": r.get("q"), "hops": r.get("h"),
                              "mention": bool(r.get("m"))})
            if "e" in r:
                c["msgs"][-1]["reps"] = r["e"]
            if len(c["msgs"]) > PER_CHAT:
                del c["msgs"][0]
            self.next_id = max(self.next_id, r["i"] + 1)
        elif "u" in r:
            m = self.find(cid, r["u"])
            if m and "e" in r:
                m["reps"] = r["e"]
            elif m:
                m["status"], m["note"] = r["s"], r.get("n", "")
        elif "r" in r:
            self.chat(cid)["read"] = r["r"]
            self.next_id = max(self.next_id, r["r"] + 1)
        elif "d" in r:
            m = self.find(cid, r["d"])
            if m:
                self.chats[cid]["msgs"].remove(m)
        elif "N" in r:
            self.chat(cid)["name"] = r["N"]
        elif "D" in r:
            self.chats.pop(cid, None)
        elif "R" in r:
            self._rename(cid, r["R"])

    async def load(self):
        """Reads the file in small steps. Damaged lines (power failure while writing) are skipped."""
        try:
            f = open(self.path, "rb")
        except OSError:
            return                                  # nothing saved yet
        n = 0
        try:
            t = hal.ticks_ms()
            while True:
                line = f.readline()
                if not line:
                    break
                n += 1
                self.torn = not line.endswith(b"\n")
                try:
                    self._apply(json.loads(line.decode("utf-8")))
                except (ValueError, KeyError, TypeError):  # UnicodeError is a ValueError
                    pass
                if hal.ticks_diff(hal.ticks_ms(), t) > 10:
                    await hal.sleep_ms(1)
                    t = hal.ticks_ms()
        finally:
            f.close()
        self.lines = n
        for c in self.chats.values():
            new = [m for m in c["msgs"] if not m["own"] and m["id"] > c["read"]]
            c["unread"], c["mention"] = len(new), any(m["mention"] for m in new)
            for m in c["msgs"]:
                if m["status"] == "pending":        # switched off while waiting for the confirmation
                    m["status"], m["note"] = "unconfirmed", "no confirmation"

    def due(self):
        return bool(self.pending) and hal.ticks_diff(hal.ticks_ms(), self.since) >= FLUSH_S * 1000

    def flush(self):
        """Appends the changes to the file. Without space the chat goes on, only without saving."""
        if not self.pending:
            return
        lines, self.pending, self.since = self.pending, [], None
        perf.begin("flash:messages")
        t0 = hal.ticks_ms()
        try:
            with open(self.path, "a") as f:
                f.write(("\n" if self.torn else "") + "\n".join(lines) + "\n")
            self.torn = False
            self.lines += len(lines)
            self.error = ""
        except OSError as e:
            self.error = "messages could not be saved ({})".format(e)
            print("store:", self.error)
        perf.flash("messages", t0)

    def prune(self, oldest):
        """Drops messages older than `oldest` (Unix time) and everything beyond TOTAL."""
        ids = []
        for c in self.chats.values():
            c["msgs"] = [m for m in c["msgs"] if m["ts"] >= oldest]
            ids += [m["id"] for m in c["msgs"]]
        if len(ids) > TOTAL:
            ids.sort()
            first = ids[-TOTAL]
            for c in self.chats.values():
                c["msgs"] = [m for m in c["msgs"] if m["id"] >= first]
        for cid in [k for k, c in self.chats.items() if not c["msgs"]]:
            del self.chats[cid]
        for c in self.chats.values():               # what has been dropped is not unread any more
            c["unread"] = min(c["unread"], sum(1 for m in c["msgs"] if not m["own"]))

    def needs_compact(self):
        return self.lines > sum(len(c["msgs"]) + 2 for c in self.chats.values()) + MAX_DEAD

    async def compact(self):
        """Writes the file again, in small steps. What happens meanwhile is appended afterwards by flush()."""
        old, since = self.pending, self.since       # is contained in what is written now
        self.pending, self.since = [], None
        tmp = self.path + ".tmp"
        n = 0
        recs = []
        for c in self.chats.values():
            for m in c["msgs"]:
                recs.append((m["id"], c["id"], m))
        recs.sort(key=lambda r: r[0])
        heads = []
        for c in self.chats.values():
            if c["name"]:
                heads.append({"N": c["name"], "c": c["id"]})
            if c["read"]:
                heads.append({"r": c["read"], "c": c["id"]})
        try:
            f = open(tmp, "w")
            try:
                buf = [json.dumps(h) for h in heads]
                for _i, cid, m in recs:
                    buf.append(json.dumps(self._record(cid, m)))
                    if len(buf) >= 20:
                        f.write("\n".join(buf) + "\n")
                        n += len(buf)
                        buf = []
                        await hal.sleep_ms(5)
                if buf:
                    f.write("\n".join(buf) + "\n")
                    n += len(buf)
            finally:
                f.close()
            try:
                os.remove(self.path)
            except OSError:
                pass
            os.rename(tmp, self.path)
            self.lines = n
            self.torn = False
            self.error = ""
        except OSError as e:
            self.pending, self.since = old + self.pending, since or self.since
            self.error = "messages could not be saved ({})".format(e)
            print("store:", self.error)
