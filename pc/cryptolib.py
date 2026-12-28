"""AES-128 ECB in plain Python for the PC: stands in for the module "cryptolib" of MicroPython (tests and simulated node only)."""


def _x2(a):
    return (a << 1 ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _mul(a, b):
    out = 0
    while b:
        if b & 1:
            out ^= a
        a, b = _x2(a), b >> 1
    return out


def _box():
    box, p, q = [0x63] * 256, 1, 1
    while True:
        p ^= _x2(p)                             # times 3
        q ^= q << 1
        q ^= q << 2
        q = (q ^ q << 4) & 0xFF
        if q & 0x80:
            q ^= 0x09                           # divided by 3
        r = q | q << 8
        box[p] = (q ^ r >> 7 ^ r >> 6 ^ r >> 5 ^ r >> 4) & 0xFF ^ 0x63
        if p == 1:
            return box


BOX = _box()
INV = [0] * 256
for _i in range(256):
    INV[BOX[_i]] = _i


class aes:
    def __init__(self, key, mode):
        assert len(key) == 16 and mode == 1
        w, rc = [list(key[i:i + 4]) for i in range(0, 16, 4)], 1
        for i in range(4, 44):
            t = w[i - 1]
            if i % 4 == 0:
                t = [BOX[b] for b in t[1:] + t[:1]]
                t[0] ^= rc
                rc = _x2(rc)
            w.append([a ^ b for a, b in zip(w[i - 4], t)])
        self.keys = [sum(w[i:i + 4], []) for i in range(0, 44, 4)]

    @staticmethod
    def _mix(s, f):
        return [_mul(s[c], f[0]) ^ _mul(s[c + 1], f[1]) ^ _mul(s[c + 2], f[2]) ^ _mul(s[c + 3], f[3])
                for c, f in ((c, f[-r:] + f[:-r] if r else f) for c in (0, 4, 8, 12) for r in range(4))]

    def _block_out(self, s):
        s = [a ^ b for a, b in zip(s, self.keys[0])]
        for n in range(1, 11):
            s = [BOX[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]
            if n < 10:
                s = self._mix(s, [2, 3, 1, 1])
            s = [a ^ b for a, b in zip(s, self.keys[n])]
        return bytes(s)

    def _block_in(self, s):
        for n in range(10, 0, -1):
            s = [a ^ b for a, b in zip(s, self.keys[n])]
            if n < 10:
                s = self._mix(s, [14, 11, 13, 9])
            s = [INV[s[(i - 4 * (i % 4)) % 16]] for i in range(16)]
        return bytes([a ^ b for a, b in zip(s, self.keys[0])])

    def encrypt(self, data):
        assert len(data) % 16 == 0
        return b"".join([self._block_out(data[i:i + 16]) for i in range(0, len(data), 16)])

    def decrypt(self, data):
        assert len(data) % 16 == 0
        return b"".join([self._block_in(data[i:i + 16]) for i in range(0, len(data), 16)])
