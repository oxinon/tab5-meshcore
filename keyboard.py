"""On-screen keyboard for the Tab5: four rows, for landscape and upright, German (QWERTZ) or US layout, a second level with digits and signs."""

import display as disp
import gfx
import mesh_text

ROW_H = 62
HEIGHT = 4 * ROW_H
W = 1280
_BOTTOM = {1280: (("SIGNS", 1.5), ("@", 1), ("-", 1), (" ", 4.2), ("?", 1), ("WORD", 1.6), ("CLOSE", 1.5), ("DONE", 2)),
           720: (("SIGNS", 1.5), ("@", 1), ("-", 1), (" ", 2.3), ("?", 1), ("WORD", 2.3), ("CLOSE", 1.6), ("DONE", 2))}


def arrange(portrait):
    global W, ROW_H, HEIGHT
    W, ROW_H = (720, 78) if portrait else (1280, 62)
    HEIGHT = 4 * ROW_H


LETTERS = {"de": ("qwertzuiopü", "asdfghjklöä", "yxcvbnmß,."), "us": ("qwertyuiop", "asdfghjkl'", "zxcvbnm?,.")}
SIGNS = ("1234567890€", "!\"$%&/()=.°", "+*#'_:;<>[],")
RARE = "\\{}|~^`"                            # only for passwords, in the first row
_UPPER = {"ä": "Ä", "ö": "Ö", "ü": "Ü", "ß": "ß", ",": ";", ".": ":", "'": "\"", "?": "!"}


def upper(ch):
    return _UPPER.get(ch) or ch.upper()


class Keyboard:
    def __init__(self):
        self.layout = "de"
        self.signs = False
        self.shift = True
        self.done = "Send"
        self.pressed = None
        self.password = self.rare = False   # password: the key RARE takes the place of "Del word"

    def reset(self, done="Send", shift=True, password=False):
        self.password, self.rare = password, False
        self.signs, self.shift, self.done, self.pressed = False, shift, done, None

    def keys(self, y0):
        """-> [(key, label, box)]"""
        rows = (RARE,) + SIGNS[1:] if self.rare else SIGNS if self.signs else LETTERS.get(self.layout, LETTERS["de"])
        lines = [[(c, 1) for c in rows[0]], [(c, 1) for c in rows[1]],
                 ([] if self.signs else [("SHIFT", 1.4)]) + [(c, 1) for c in rows[2]] + [("DEL", 1.4)],
                 [("RARE", k[1]) if self.password and k[0] == "WORD" else k for k in _BOTTOM[W]]]
        out = []
        for r, line in enumerate(lines):
            unit = (W - 16) / sum(k[1] for k in line)
            x = 8.0
            for key, n in line:
                w = unit * n
                out.append((key, self._label(key), (int(x) + 3, y0 + r * ROW_H + 3, int(w) - 6, ROW_H - 6)))
                x += w
        return out

    def _label(self, key):
        if len(key) > 1:
            return {"SHIFT": "Shift", "DEL": "Del", "SIGNS": "ABC" if self.signs else "?123", "WORD": "Del word", "RARE": "\\ { } ~",
                    "CLOSE": "Close"}.get(key) or self.done
        if key == " ":
            return ""
        return upper(key) if self.shift and not self.signs else key

    def touch(self, x, y, y0):
        """-> key or None. The keys have no gaps: a tap between two keys counts for the nearer one."""
        for key, _label, (bx, by, bw, bh) in self.keys(y0):
            if bx - 3 <= x < bx + bw + 3 and by - 3 <= y < by + bh + 3:
                return key
        return None

    def apply(self, key, text):
        """Text after a key press; DONE and CLOSE are up to the caller."""
        self.pressed = key
        if key == "SHIFT":
            self.shift = not self.shift
        elif key == "SIGNS":
            self.signs, self.rare = not self.signs, False
        elif key == "RARE":
            self.signs = self.rare = not self.rare
        elif key == "DEL":
            text = text[:-1]
        elif key == "WORD":
            cut = text.rstrip().rfind(" ")
            text = text[:cut + 1] if cut >= 0 else ""
        elif len(key) == 1:
            if self.shift and not self.signs and key != " ":
                key = upper(key)
                self.shift = False
            text += key
        return text

    def draw(self, d, y0, drawn):
        """Generator; `drawn` remembers what is on the screen, only changed keys are drawn."""
        for i, (key, label, box) in enumerate(self.keys(y0)):
            on = key == self.pressed or (key == "SHIFT" and self.shift)
            sig = (label, box, on)
            old = drawn.get(("key", i))
            if old == sig:
                continue
            drawn[("key", i)] = sig
            x, y, w, h = box
            fill = disp.ACCENT if on or key == "DONE" else disp.BUTTON if len(key) == 1 else gfx.CARD
            if not old or old[1] != box:            # at the same place the key simply covers the old one, without a dark moment
                d.rect(x - 3, y - 3, w + 7, h + 6, disp.BLACK, fill=True)
            d.round_rect(x, y, x + w, y + h, 10, fill)
            if label:
                label = mesh_text.shown(label).strip()      # the font has no "ß": the key shows "ss"
                mesh_text.draw(d, label, x + w // 2 - mesh_text.width(d, label) // 2, y + h // 2 - 14,
                               gfx.ink(fill) if fill == disp.ACCENT else disp.FG, bg=fill)
            yield
