"""Packed upload of the logo: the browser packs (LGP1, system.html logoPack), the Tab5 unpacks (logo.unpack).
Reason: receiving more over TLS stopped the Tab5 (watchdog) -- over HTTPS only <= 32 KB."""
import asyncio
import json
import os
import re
import shutil
import subprocess

import pytest

import logo
import webserver

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(HERE, "..", "..", "web", "system.html")


def _js_pack(w, h, max_colors=256):
    """Run logoPack() from system.html in Node -> (bytes, pixels RGB as a list)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = open(HTML, encoding="utf-8").read()
    fn = re.search(r"function logoPack\(id, maxColors\) \{.*?\n\}\n", src, re.S).group(0)
    js = fn + """
const w = %d, h = %d, d = new Uint8ClampedArray(w * h * 4);
for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
  const i = (y * w + x) * 4, inLogo = x > 10 && x < w - 10 && y > 5 && y < h - 5;
  d[i] = inLogo ? 201 : 0; d[i + 1] = inLogo ? 161 : 0; d[i + 2] = inLogo ? 90 : 0; d[i + 3] = 255;
  if (x %% 37 === 0) { d[i] = 238; d[i + 1] = 240; d[i + 2] = 242; }
}
global.Blob = class { constructor(parts) { this.parts = parts; } };
const p = logoPack({data: d, width: w, height: h}, %d);
process.stdout.write(JSON.stringify({bytes: Array.from(p.blob.parts[0]), size: p.size, colors: p.colors,
  px: Array.from(d)}));
""" % (w, h, max_colors)
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    return bytes(r["bytes"]), r["px"], r


def test_js_pack_and_python_unpack_match():
    data, px, r = _js_pack(800, 180)
    assert r["size"] == len(data) < logo.UPLOAD_MAX_TLS and r["colors"] == 3
    bmp = logo.unpack(data)
    inf = logo.parse_header(bytes(bmp[:logo.HEADER]))
    assert (inf["w"], inf["h"], inf["bottom_up"]) == (800, 180, True)
    rb = inf["row_bytes"]
    for (x, y) in ((0, 0), (20, 20), (37, 90), (799, 179), (400, 100)):
        o = logo.HEADER + (179 - y) * rb + 3 * x
        i = (y * 800 + x) * 4
        assert tuple(bmp[o:o + 3]) == (px[i + 2], px[i + 1], px[i]), (x, y)


@pytest.mark.parametrize("bad", [b"LGP1", b"LGP1" + bytes([0, 4, 1, 0, 1, 0]) + b"\x00\x00\x00",  # too wide
                                 b"LGP1" + bytes([2, 0, 1, 0, 1, 0]) + b"\x00\x00\x00" + bytes([1, 0]),   # line too short
                                 b"LGP1" + bytes([2, 0, 1, 0, 1, 0]) + b"\x00\x00\x00" + bytes([2, 5]),   # Index
                                 b"LGP1" + bytes([2, 0, 1, 0, 1, 0]) + b"\x00\x00\x00" + bytes([2, 0, 1, 0])])
def test_unpack_rejects_damaged(bad):
    with pytest.raises(ValueError):
        logo.unpack(bad)


class _Reader:
    def __init__(self, data):
        self.data = data

    async def readexactly(self, n):
        out, self.data = self.data[:n], self.data[n:]
        return out


def test_receive_packed_logo_and_tls_limit(demo):
    data, _, _ = _js_pack(300, 60)
    inf = asyncio.run(webserver._receive_logo(_Reader(data), {":stream": len(data)}, secure=True))
    assert (inf["w"], inf["h"]) == (300, 60) and logo.info()["w"] == 300
    big = b"BM" + bytes(logo.UPLOAD_MAX_TLS)
    with pytest.raises(ValueError):                       # over HTTPS: too large -> message instead of a crash
        asyncio.run(webserver._receive_logo(_Reader(big), {":stream": len(big)}, secure=True))
