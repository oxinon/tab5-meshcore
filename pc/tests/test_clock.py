"""Logo on the clock page (the cards on the right: test_app.py)."""
import display as disp
import M5
import screens


def test_logo_is_scaled_by_firmware(demo, tmp_path):
    import logo
    import struct
    w, h = 800, 180
    rb = (w * 3 + 3) & ~3
    b = bytearray(54 + rb * h)
    struct.pack_into("<2sIHHI", b, 0, b"BM", len(b), 0, 0, 54)
    struct.pack_into("<IiiHHIIiiII", b, 14, 40, w, h, 1, 24, 0, rb * h, 2835, 2835, 0, 0)
    with open(logo.PATH, "wb") as f:
        f.write(bytes(b))
    logo.changed()
    cfg, _ = demo
    d = disp.Display()
    M5.Lcd.bmp_calls = []
    screens.draw_screen(d, "clock", cfg)
    x, y, sx, sy = M5.Lcd.bmp_calls[-1]
    assert sx == sy and abs(sx - 0.7) < 0.01                    # 800 -> 560 px wide (left column)


def test_logo_blend_in_small_steps(tmp_path, monkeypatch):
    """Colour scheme with a background that is not black: the logo is converted line by line (Tab5: 1.7 s in one go)."""
    import logo
    w, h = 40, 12
    rb = logo._row_bytes(w)
    import struct
    b = bytearray(logo.HEADER + rb * h)
    struct.pack_into("<2sIHHI", b, 0, b"BM", len(b), 0, 0, logo.HEADER)
    struct.pack_into("<IiiHHIIiiII", b, 14, 40, w, h, 1, 24, 0, rb * h, 2835, 2835, 0, 0)
    p = tmp_path / "logo.bmp"
    p.write_bytes(bytes(b))
    monkeypatch.setattr(logo, "PATH", str(p))
    monkeypatch.setattr(logo, "_cache_blend", None)
    monkeypatch.setattr(logo, "_cache_bytes", None)
    inf = logo.info(str(p))
    steps = list(logo.blend_steps(inf, 0x101418))
    assert len(steps) == h + 1 and logo.blended_ready(0x101418)          # 1 reading step (16 KB) + 1 per line
    assert list(logo.blend_steps(inf, 0x101418)) == []             # from the cache afterwards
    out = logo._blended_bytes(inf, 0x101418)
    assert out[logo.HEADER:logo.HEADER + 3] == bytes((0x18, 0x14, 0x10))   # black -> background (B, G, R)
    assert logo.blended_ready(0)
