"""Keys of a USB keyboard: layouts, dead keys, repetition, events of the driver and operation of the pages."""
import hashlib

import pytest

import qr
import usb_keyboard as U


@pytest.fixture(autouse=True)
def fresh():
    U.DECODER.__init__()
    del U.KEYS[:]
    U.STATE.update(device="", text="not connected")
    yield
    U.STATE.update(device="", text="not connected")
    del U.KEYS[:]


def typed(dec, *codes, mods=0):
    out = []
    for c in codes:
        out += dec.report(mods, (c,), 0) + dec.report(0, (), 0)
    return out


def test_layouts():
    c = U.char
    assert c(0x1C, 0, "de") == "z" and c(0x1C, 0, "us") == "y" and c(0x1D, 2, "de") == "Y"
    assert [c(x, 0, "de") for x in (0x2F, 0x33, 0x34, 0x2D)] == list("üöäß") and c(0x34, 0x20, "de") == "Ä"
    assert c(0x24, 2, "de") == "/" and c(0x24, 2, "us") == "&" and c(0x14, 0x40, "de") == "@" and c(0x08, 0x40, "de") == "€"
    assert c(0x04, 0, "de", caps=True) == "A" and c(0x04, 2, "de", caps=True) == "a" and c(0x33, 0, "de", caps=True) == "Ö"
    assert c(0x1E, 0, "de", caps=True) == "1" and c(0x36, 0, "de", caps=True) == ","
    assert c(0x04, 1, "de") == "" and c(0x04, 4, "de") == "" and c(0x04, 0x40, "de") == ""      # Ctrl, Alt, AltGr without a sign
    assert c(0x59, 0, "de") == "1" and c(0x62, 0, "de") == "0" and c(0x63, 0, "de") == "," and c(0x57, 0, "us") == "+"


def test_two_keys_at_once_and_names():
    d = U.Decoder()
    assert d.report(0, (0x0B,), 0) == ["h"]
    assert d.report(0, (0x0B, 0x04), 0) == ["a"]                # the next key before the first is released
    assert d.report(0, (0x04,), 0) == []
    assert d.report(0, (), 0) == []
    assert typed(d, 0x28, 0x29, 0x3B, 0x52, 0x2A) == ["ENTER", "ESC", "F2", "UP", "BACKSPACE"]
    assert typed(d, 0x2A, mods=1) == ["WORD"]
    typed(d, U.CAPS)
    assert typed(d, 0x04) == ["A"]


def test_dead_keys():
    d = U.Decoder()
    assert typed(d, 0x2E, 0x08) == ["é"] and typed(d, 0x35, 0x2C) == ["^"] and typed(d, 0x2E, 0x15) == ["´", "r"]
    assert typed(d, 0x2E, 0x2A, 0x08) == ["BACKSPACE", "e"]


def test_repeat():
    d = U.Decoder()
    d.report(0, (0x04,), 1000)
    assert d.repeat(1100) == [] and d.repeat(1000 + U.DELAY_MS) == ["a"] and d.repeat(1001 + U.DELAY_MS) == []
    assert d.repeat(1000 + U.DELAY_MS + U.REPEAT_MS) == ["a"]
    d.report(0, (), 1600)
    assert d.repeat(9000) == []
    d.report(0, (0x28,), 1000)
    assert d.repeat(9000) == []                                 # Enter must not send twice


def test_events_of_the_driver():
    dev = {"protocol": "keyboard", "vid": 0x46D, "pid": 0xC31C}
    U.event(dict(dev, event="connected"), 0)
    assert U.STATE == {"device": "046d:c31c", "text": "connected"}
    U.event(dict(dev, event="input", modifiers=0, keys=(0x04,), rollover=False), 0)
    U.event(dict(dev, event="input", modifiers=0, keys=(), rollover=True), 0)
    U.event({"protocol": "mouse", "event": "input", "buttons": 1, "dx": 1, "dy": 1}, 0)
    assert U.KEYS == ["a"]
    U.event(dict(dev, event="disconnected"), 0)
    assert not U.STATE["device"] and U.DECODER.repeat(99999) == []
    U.put(["x"] * 500)
    assert len(U.KEYS) == U.MAX_KEYS


def test_qr_code():
    """The code was read with an independent reader (zxing); its picture must stay the same."""
    link = b"meshcore://channel/add?name=Familie&secret=" + b"4b" * 16
    rows = qr.rows(link)
    assert len(rows) == 37 and set(b"".join(rows)) == {0, 1}
    assert hashlib.sha256(b"".join(bytes(r) for r in rows)).hexdigest() == "2c67a3ee1824e0c07a1efa9223b47cca558c558f3f1c445d56e62f46b839f52d"
    assert [len(qr.rows(b"x" * n)) for n in (1, 14, 15, 122, 123, 180, 181, 213)] == [21, 21, 25, 45, 49, 53, 57, 57]
    with pytest.raises(ValueError):
        qr.rows(b"x" * 214)
