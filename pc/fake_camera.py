"""Simulated camera (module "camera" of the firmware): every picture shows the next text of the list as a QR code, the last one stays."""


class _Code:
    def __init__(self, text):
        self.text = text

    def payload(self):
        if isinstance(self.text, Exception):
            raise self.text
        return self.text


class _Image:
    def __init__(self, text, size):
        self.text, self.size = text, size

    def find_qrcodes(self):
        return [] if self.text is None else [_Code(self.text)]


class Camera:
    RGB565, FRAME_QVGA, FRAME_VGA = 1, 2, 3

    def __init__(self, texts, broken=False):
        self.texts, self.broken = list(texts), broken
        self.on, self.starts = False, 0

    def init(self, pixformat, framesize):
        if self.broken:
            raise OSError("no sensor")
        assert not self.on, "started twice"
        self.on = True
        self.starts += 1
        self.size = framesize

    def set_framesize(self, size):
        assert self.on
        self.size = size

    def set_hmirror(self, _on):
        pass

    def snapshot(self, into=None):
        assert self.on
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        if into is None:
            return _Image(text, self.size)
        assert into.size == self.size, "picture of another size"
        into.text = text

    def deinit(self):
        self.on = False
