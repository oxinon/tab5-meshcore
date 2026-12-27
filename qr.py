"""QR codes (ISO 18004): bytes, versions 1-10, error correction M, always mask 0. Enough for 213 bytes.

matrix(data) is a generator (yields now and then, it takes some 10 ms on the device) and returns the rows, 1 = dark.
Readers accept every mask; choosing the best one would cost more time than all the rest.
"""

# version: error correction bytes per block, ((blocks, data bytes), ...), positions of the alignment patterns
_V = ((10, ((1, 16),), ()), (16, ((1, 28),), (6, 18)), (26, ((1, 44),), (6, 22)), (18, ((2, 32),), (6, 26)), (24, ((2, 43),), (6, 30)),
      (16, ((4, 27),), (6, 34)), (18, ((4, 31),), (6, 22, 38)), (22, ((2, 38), (2, 39)), (6, 24, 42)), (22, ((3, 36), (2, 37)), (6, 26, 46)),
      (26, ((4, 43), (1, 44)), (6, 28, 50)))
MAX_BYTES = 213
FORMAT = 0x5412                 # level M, mask 0, with its check bits

_EXP = bytearray(512)
_LOG = bytearray(256)


def _tables():
    x = 1
    for i in range(255):
        _EXP[i] = _EXP[i + 255] = x
        _LOG[x] = i
        x = x << 1 ^ (0x11D if x & 128 else 0)


def _generator(n):
    g = [1]
    for i in range(n):
        h = g + [0]
        for j in range(len(g)):
            if g[j]:
                h[j + 1] ^= _EXP[_LOG[g[j]] + i]
        g = h
    return bytes([_LOG[c] for c in g[1:]])      # a coefficient is never 0 for the sizes used here


def _rest(data, gen):
    n = len(gen)
    r = bytearray(n)
    for b in data:
        f = b ^ r[0]
        for i in range(n - 1):
            r[i] = r[i + 1]
        r[n - 1] = 0
        if f:
            f = _LOG[f]
            for i in range(n):
                r[i] ^= _EXP[f + gen[i]]
    return r


def _codewords(data, ec, blocks, wide):
    total = sum([n * k for n, k in blocks])
    raw = bytearray(total)
    size = bytes((len(data) >> 8, len(data) & 255)) if wide else bytes((len(data),))
    head = b"\4" + size + data + b"\0"                      # half bytes: mode 4, length, data, end
    for i in range(1, len(head)):                           # shifted by 4 bits
        if i <= total:
            raw[i - 1] = (head[i - 1] & 15) << 4 | head[i] >> 4
    start = len(data) + 1 + len(size)
    for i in range(start, total):
        raw[i] = 0x11 if (i - start) % 2 else 0xEC
    yield
    gen = _generator(ec)
    parts, i = [], 0
    for n, k in blocks:
        for _ in range(n):
            part = bytes(raw[i:i + k])
            parts.append((part, _rest(part, gen)))
            i += k
            yield
    out = bytearray()
    for j in range(max([k for _n, k in blocks])):
        for p, _r in parts:
            if j < len(p):
                out.append(p[j])
    for j in range(ec):
        for _p, r in parts:
            out.append(r[j])
    return out


def matrix(data):
    if not _EXP[0]:
        _tables()
    version = 1
    for ec, blocks, align in _V:
        if len(data) + (3 if version > 9 else 2) <= sum([n * k for n, k in blocks]):
            break
        version += 1
    else:
        raise ValueError("too long for a QR code")
    n = 17 + 4 * version
    m = [bytearray(b"\2" * n) for _ in range(n)]            # 2 = still free
    for y0, x0 in ((0, 0), (0, n - 7), (n - 7, 0)):         # finder patterns with their white border
        for y in range(max(0, y0 - 1), min(n, y0 + 8)):
            for x in range(max(0, x0 - 1), min(n, x0 + 8)):
                r = max(abs(y - y0 - 3), abs(x - x0 - 3))
                m[y][x] = 1 if r in (0, 1, 3) else 0
    yield
    for i in range(8, n - 8):
        m[6][i] = m[i][6] = 1 - i % 2
    for cy in align:
        for cx in align:
            if (cy, cx) in ((6, 6), (6, n - 7), (n - 7, 6)):
                continue
            for y in range(-2, 3):
                for x in range(-2, 3):
                    m[cy + y][cx + x] = 0 if max(abs(y), abs(x)) == 1 else 1
    for i in range(15):
        b = FORMAT >> i & 1
        m[i if i < 6 else i + 1 if i < 8 else n - 15 + i][8] = b
        m[8][n - 1 - i if i < 8 else 7 if i == 8 else 14 - i] = b
    m[n - 8][8] = 1
    if version >= 7:
        r = version
        for _ in range(12):
            r = r << 1 ^ (0x1F25 if r >> 11 else 0)
        bits = version << 12 | r
        for i in range(18):
            m[i // 3][n - 11 + i % 3] = m[n - 11 + i % 3][i // 3] = bits >> i & 1
    yield
    words = yield from _codewords(data, ec, blocks, version > 9)
    k, total = 0, len(words) * 8
    x, up = n - 1, True
    while x > 0:
        if x == 6:
            x = 5
        for y in (range(n - 1, -1, -1) if up else range(n)):
            row = m[y]
            for c in (x, x - 1):
                if row[c] == 2:
                    b = words[k >> 3] >> (7 - (k & 7)) & 1 if k < total else 0
                    k += 1
                    row[c] = b if (y + c) & 1 else b ^ 1
        yield
        up = not up
        x -= 2
    return m


def rows(data):
    """Everything in one go (tests)."""
    g = matrix(data)
    while True:
        try:
            next(g)
        except StopIteration as e:
            return e.value
