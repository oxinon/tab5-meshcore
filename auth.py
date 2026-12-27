"""
Login of the web interface: one admin with user name and password, plus further accounts with roles.

- Roles: admin (everything), operator (operate and acknowledge: app.OPERATOR_POST), viewer (look only).
  The main account in auth.json is the admin; further accounts are in "others"
  [{"user", "salt", "hash", "iter", "role"}] and only the admin creates them (set password, delete).

- Credentials in /flash/auth.json (not in the settings file, so that /api/config never shows them):
  {"user": "admin", "salt": hex, "hash": hex, "iter": n, "initial": "<initial password>" | ""}
  Password as salted SHA-256 with n iterations (hardware SHA of the ESP32).
- Without an auth.json a random initial password is made at the start. It is shown on the display and in
  the serial log while booting until it is changed; after the first login the web interface asks for an own one.
- Forgotten: over USB  mpremote exec "import auth; auth.reset()"  -> new initial password at the next start.
- Sessions in RAM (cookie "sid", HttpOnly, SameSite=Strict, over HTTPS Secure): valid for 8 h without activity
  and 7 days in total, at most MAX_SESSIONS. A restart logs everybody out.
- Failed attempts per address: from 5 failures on a growing lock (30 s, 60 s, ... up to 15 min).
"""

import json
import os

try:
    import hashlib
except ImportError:  # pragma: no cover
    import uhashlib as hashlib

import config_store
import live_state

ITER = 2000
SESSION_IDLE_MS = 8 * 3600 * 1000
SESSION_MAX_MS = 7 * 24 * 3600 * 1000
MAX_SESSIONS = 16
FAIL_FREE = 5
COOKIE = "sid"
MIN_PASSWORD = 8

_auth = None
_sessions = {}      # token -> [created_ms, last_ms, user, role]
ROLES = ("admin", "operator", "viewer")
_fails = {}         # address -> [count, locked_until_ms]


def _file():
    return config_store.path("auth.json")


def _hex(b):
    return "".join("{:02x}".format(x) for x in b)


def _rand(n):
    try:
        return os.urandom(n)
    except (AttributeError, NotImplementedError):  # pragma: no cover
        import random
        return bytes(random.getrandbits(8) for _ in range(n))


def _hash(password, salt_hex, n):
    salt = bytes(int(salt_hex[i:i + 2], 16) for i in range(0, len(salt_hex), 2))
    pw = str(password).encode("utf-8")
    d = hashlib.sha256(salt + pw).digest()
    for _ in range(n - 1):
        d = hashlib.sha256(d + salt).digest()
    return _hex(d)


def _same(a, b):
    """Comparison in constant time."""
    if len(a) != len(b):
        return False
    r = 0
    for x, y in zip(a, b):
        r |= ord(x) ^ ord(y)
    return r == 0


def _new_password():
    abc = "abcdefghjkmnpqrstuvwxyz23456789"      # without 0/o, 1/l/i
    return "".join(abc[b % len(abc)] for b in _rand(10))


def _save(a):
    tmp = _file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(a, f)
    try:
        os.remove(_file())
    except OSError:
        pass
    os.rename(tmp, _file())


def _make(user, password, initial=""):
    salt = _hex(_rand(16))
    return {"user": user, "salt": salt, "hash": _hash(password, salt, ITER), "iter": ITER, "initial": initial}


def load():
    """Load auth.json; if it is missing, make an initial password. -> dict"""
    global _auth
    if _auth is not None:
        return _auth
    try:
        with open(_file()) as f:
            a = json.load(f)
        if a.get("user") and a.get("hash") and a.get("salt"):
            if not isinstance(a.get("others"), list):
                a["others"] = []
            _auth = a
            return _auth
    except (OSError, ValueError):
        pass
    pw = _new_password()
    _auth = _make("admin", pw, pw)
    _auth["others"] = []
    try:
        _save(_auth)
    except OSError as e:
        print("auth: cannot save", repr(e))
    print("auth: initial login  admin / {}".format(pw))
    return _auth


def reset():
    """Access forgotten (over USB): new initial password for 'admin' at the next start."""
    global _auth
    try:
        os.remove(_file())
    except OSError:
        pass
    _auth = None
    _sessions.clear()
    print("auth: reset - a new initial password is shown at the next start")


def user():
    return load()["user"]


def initial_password():
    """Initial password as long as it has not been changed (for the display), otherwise ''."""
    return load().get("initial") or ""


def must_change():
    return bool(initial_password())


# ---------------------------------------------------------------------
# Fehlversuche
# ---------------------------------------------------------------------
def locked_s(addr):
    """Seconds this address is still locked (0 = free)."""
    f = _fails.get(addr)
    if not f or not f[1]:
        return 0
    left = live_state.ticks_diff(f[1], live_state.ticks_ms())
    return max(0, (left + 999) // 1000)


def _fail(addr):
    f = _fails.get(addr) or [0, 0]
    f[0] += 1
    if f[0] >= FAIL_FREE:
        wait = min(900, 30 * (2 ** (f[0] - FAIL_FREE)))
        f[1] = live_state.ticks_add(live_state.ticks_ms(), wait * 1000)
    _fails[addr] = f
    if len(_fails) > 32:                 # limit the memory: drop the oldest entries
        for k in list(_fails)[:len(_fails) - 32]:
            del _fails[k]


def verify(username, password, addr="?"):
    """-> (ok, message, user, role). Respects the lock after failed attempts."""
    a = load()
    wait = locked_s(addr)
    if wait:
        return False, "Too many failed attempts - try again in {} s".format(wait), None, None
    name = str(username or "").strip()
    for rec, role in [(a, "admin")] + [(o, o.get("role", "viewer")) for o in a.get("others") or ()]:
        ok_user = _same(name, rec["user"])
        ok_pw = _same(_hash(password or "", rec["salt"], int(rec.get("iter", ITER))), rec["hash"])
        if ok_user and ok_pw:
            _fails.pop(addr, None)
            return True, "OK", rec["user"], role
    _fail(addr)
    return False, "User name or password wrong", None, None


def check(username, password, addr="?"):
    """-> (ok, Meldung)."""
    ok, msg, _u, _r = verify(username, password, addr)
    return ok, msg


def change(current, new_user, new_password, addr="?"):
    """Change user name/password. -> (ok, message)"""
    a = load()
    ok, msg, _u, role = verify(a["user"], current, addr)
    if ok and role != "admin":
        ok, msg = False, "Current password wrong"
    if not ok:
        return False, "Current password wrong" if msg.startswith("User name") else msg
    new_user = str(new_user or a["user"]).strip()
    if not new_user or len(new_user) > 32 or any(c in new_user for c in " :;\"'<>\\/"):
        return False, "User name: 1-32 characters, no spaces or special characters"
    new_password = str(new_password or "")
    if len(new_password) < MIN_PASSWORD:
        return False, "Password: at least {} characters".format(MIN_PASSWORD)
    if len(new_password) > 128:
        return False, "Password: at most 128 characters"
    if new_password == a.get("initial"):
        return False, "Please choose a new password, not the initial one"
    if any(o["user"] == new_user for o in a.get("others") or ()):
        return False, "User name already used by another account"
    global _auth
    others = a.get("others") or []
    _auth = _make(new_user, new_password, "")
    _auth["others"] = others
    _save(_auth)
    return True, "Saved"


# ---------------------------------------------------------------------
# Further accounts (admin only)
# ---------------------------------------------------------------------
def users():
    a = load()
    a.setdefault("others", [])
    return [{"user": a["user"], "role": "admin"}] + [{"user": o["user"], "role": o.get("role", "viewer")}
                                                    for o in a.get("others") or ()]


def _check_name_pw(name, password):
    if not name or len(name) > 32 or any(c in name for c in " :;\"'<>\\/"):
        return "User name: 1-32 characters, no spaces or special characters"
    if password is not None:
        if len(password) < MIN_PASSWORD:
            return "Password: at least {} characters".format(MIN_PASSWORD)
        if len(password) > 128:
            return "Password: at most 128 characters"
    return None


def set_user(name, password, role):
    """Create or change an account (role; password if given). -> (ok, message)"""
    a = load()
    a.setdefault("others", [])
    name = str(name or "").strip()
    if role not in ("operator", "viewer"):
        return False, "Role: operator or viewer"
    if name == a["user"]:
        return False, "This is the admin account"
    pw = None if password in (None, "") else str(password)
    rec = None
    for o in a["others"]:
        if o["user"] == name:
            rec = o
    if rec is None and pw is None:
        return False, "Password required for a new account"
    err = _check_name_pw(name, pw)
    if err:
        return False, err
    if rec is None:
        if len(a["others"]) >= 15:
            return False, "At most 15 further accounts"
        rec = {"user": name}
        a["others"].append(rec)
    if pw is not None:
        n = _make(name, pw)
        rec.update(salt=n["salt"], hash=n["hash"], iter=n["iter"])
    rec["role"] = role
    _save(a)
    for k, s in list(_sessions.items()):       # The role counts at once; log out on a new password
        if s[2] == name:
            if pw is not None:
                del _sessions[k]
            else:
                s[3] = role
    return True, "Saved"


def delete_user(name):
    a = load()
    a.setdefault("others", [])
    n = len(a["others"])
    a["others"] = [o for o in a["others"] if o["user"] != name]
    if len(a["others"]) == n:
        return False, "Unknown account"
    _save(a)
    for k, s in list(_sessions.items()):
        if s[2] == name:
            del _sessions[k]
    return True, "Deleted"


# ---------------------------------------------------------------------
# Sitzungen
# ---------------------------------------------------------------------
def login(addr="?", user=None, role="admin"):
    """Create a new session -> token for the cookie."""
    now = live_state.ticks_ms()
    tok = _hex(_rand(16))
    if len(_sessions) >= MAX_SESSIONS:
        oldest = min(_sessions, key=lambda k: _sessions[k][1])
        del _sessions[oldest]
    _sessions[tok] = [now, now, user or load()["user"], role]
    return tok


def logout(token):
    _sessions.pop(token or "", None)


def logout_all(keep=None):
    for k in list(_sessions):
        if k != keep:
            del _sessions[k]


def valid(token):
    """Is the session valid? Extends it at the same time (sliding)."""
    s = _sessions.get(token or "")
    if not s:
        return False
    now = live_state.ticks_ms()
    if live_state.ticks_diff(now, s[1]) > SESSION_IDLE_MS or live_state.ticks_diff(now, s[0]) > SESSION_MAX_MS:
        del _sessions[token]
        return False
    s[1] = now
    return True


def session(token):
    """(user, role) of a valid session or (None, None)."""
    s = _sessions.get(token or "")
    return (s[2], s[3]) if s else (None, None)


def token_from(headers):
    """Cookie "sid" from the request headers."""
    for part in (headers.get("cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v.strip()
    return ""


def cookie(token, secure, max_age=None):
    c = "{}={}; Path=/; HttpOnly; SameSite=Strict".format(COOKIE, token)
    if max_age is not None:
        c += "; Max-Age={}".format(max_age)
    if secure:
        c += "; Secure"
    return c
