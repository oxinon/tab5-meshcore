"""Managing a repeater by radio: login, status, console, on the display and through the API."""
import asyncio
import json
import struct

import pytest

import app
import app_screens as A
import fake_node
import mesh_proto as P
import repeater
import screens
from test_app import api, loaded, render, tap  # noqa: F401 (loaded is a fixture)
from test_mesh import _clock, dm, play, until  # noqa: F401

KEY = fake_node.pubkey(2).hex()                 # RP-Turm


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(repeater, "MIN_MS", 400)
    monkeypatch.setattr(repeater, "MAX_MS", 400)


def test_login_status_console(tmp_path):
    async def story(node, m):
        R = m.repeaters
        s = R.session(KEY)
        assert not (await R.login(fake_node.pubkey(0).hex(), "geheim"))[0]                  # a person, not a repeater
        assert not (await R.command(KEY, "ver"))[0] and not node.remote                     # not logged in
        r = await R.login(KEY, "falsch")
        assert not r[0] and "wrong password" in r[1] and not s["role"] and not s["busy"]
        assert (await R.login(KEY, "gast"))[0] and s["role"] == "guest"
        assert (await R.status(KEY))[0] and not (await R.command(KEY, "ver"))[0]
        rows = dict(repeater.status_rows(s["status"]))
        assert rows["Battery"] == "4.01 V" and rows["Running for"] == "12 d 0 h" and rows["Last signal"] == "-87 dBm, SNR 6.5"
        assert rows["Airtime sent"] == "1 h 30 min (0.5 %)" and rows["Receive errors"] == "14" and rows["Duplicates"] == "9120 flood, 312 direct"
        assert (await R.login(KEY, "geheim"))[0] and s["role"] == "admin"
        s["role"] = ""
        assert (await R.login(KEY, ""))[0] and s["role"] == "admin"                         # the repeater remembers
        two = await asyncio.gather(R.command(KEY, "ver"), R.status(KEY))
        assert [x[0] for x in two] == [True, False] and s["log"][-1][2].startswith("v1.19.0")
        assert (await R.command(KEY, "neighbors"))[0]
        assert s["log"][-1][2] == "Alice: 2 min ago, SNR 9.5\ndeadbeef: 45 s ago, SNR -2.5"
        assert (await R.command(KEY, "set guest.password hallo"))[0] and s["log"][-2][2] == "set guest.password ****"
        assert (await R.command(KEY, "reboot"))[0] and node.remote[-1] == "reboot"          # does not wait for an answer
        node.radio_time = 0.7                                                               # too late: shown all the same
        assert not (await R.command(KEY, "clock"))[0] and s["log"][-1][1] == "!"
        assert await until(lambda: "UTC" in s["log"][-1][2])
        assert dm(2) not in m.store.chats                                                   # never a message in the chats
        node.refuse[2] = 3
        assert (await R.command(KEY, "ver"))[1].startswith("table") and not s["busy"]
        assert "geheim" not in json.dumps(s)
        node.incoming(node.dm(2, "normal"))
        assert await until(lambda: dm(2) in m.store.chats)
    play(tmp_path, story)


def test_protocol_and_risky_commands():
    assert P.repeater_status(bytes(20)) is None
    old = P.repeater_status(bytes(8) + struct.pack("<H", 3900) + bytes(46))
    assert old["battery"] == 3900 and old["rx_errors"] == 0 and repeater.status_rows(old)
    assert P.login_role(b"\x85\x00" + bytes(6)) == "admin"                                  # old firmware does not say it
    assert all(repeater.risky(c) for c in ("reboot", " Password x", "set radio 1,2", "erase")) and not any(repeater.risky(c) for c in ("ver", "get radio", "rebooted"))


def test_pages(loaded):                                                                     # noqa: F811
    cfg, m = loaded
    m.contacts[KEY] = dict(m.contacts[KEY], name="RP-Türm")
    A.on_nav("contacts")
    A.S["contact"] = KEY
    assert "Manage" in render("contacts", cfg) and tap("contacts", cfg, A.ACTIONS[0]) == "full"
    assert "Log in" in render("contacts", cfg)
    for k in "geheim":
        assert screens.key("contacts", k, cfg) is True
    tx = render("contacts", cfg, False)
    assert "*****m" in tx and "geheim" not in tx
    assert screens.key("contacts", "ENTER", cfg) is True and len(app.JOBS) == 1
    app.JOBS.pop().close()
    s = m.repeaters.session(KEY)
    s.update(role="admin", at=1, status=P.repeater_status(bytes(8) + struct.pack("<HHhh", 4100, 0, -110, -80) + bytes(48)))
    A.S["rep"].update(text="", typing=False)
    tx = render("contacts", cfg, False)
    assert "4.10 V" in tx and "Get status" in tx and "-110 dBm" in tx
    b = A._node_boxes()
    assert tap("contacts", cfg, b[4]) and not app.JOBS and "Really restart?" in render("contacts", cfg, False)
    assert tap("contacts", cfg, b[4]) and len(app.JOBS) == 1
    app.JOBS.pop().close()
    assert tap("contacts", cfg, A.R_TABS[1][2]) == "full"
    s["log"] += [(1, ">", "neighbors"), (1, "<", "Alice: 2 min ago\nBob: 3 min ago"), (1, ">", "x" * 300)]
    tx = render("contacts", cfg)
    assert "> neighbors" in tx and any("Bob" in t for t in tx)
    for k in "reboot":
        screens.key("contacts", k, cfg)
    screens.key("contacts", "ENTER", cfg)
    assert not app.JOBS and any("again to confirm" in t for t in render("contacts", cfg, False))
    screens.key("contacts", "ENTER", cfg)
    assert len(app.JOBS) == 1 and A.S["rep"]["text"] == ""
    app.JOBS.pop().close()
    assert screens.touch("contacts", 300, A.NAV_Y - 30, cfg) == "full" and A.S["rep"]["typing"]
    render("contacts", cfg)
    assert screens.key("contacts", "ESC", cfg) == "full" and screens.key("contacts", "ESC", cfg) == "full" and A.S["rep"] is None


def test_api(loaded):                                                                       # noqa: F811
    cfg, m = loaded
    st, d = api("GET", "/api/repeater?key=" + KEY)
    assert st == 200 and d["role"] == "" and d["status"] == [] and api("GET", "/api/repeater?key=" + "ab" * 32)[0] == 404
    assert "/api/repeater" in app.ADMIN_GET
    assert api("POST", "/api/node", {"op": "rep_login", "key": KEY, "password": "x"})[1]["ok"] and len(app.JOBS) == 1
    app.JOBS.pop().close()
    m.repeaters.session(KEY)["busy"] = "cli"
    assert not api("POST", "/api/node", {"op": "rep_status", "key": KEY})[1]["ok"] and not app.JOBS
