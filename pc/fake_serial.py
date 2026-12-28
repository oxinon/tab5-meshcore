"""
Module "usbhost" of the firmware for tests on the PC: SerialHost connects to the simulated node over TCP, the frames are the
same. The socket has one owner at a time, like on the device.
"""
import socket


class Usb:
    def __init__(self, port=0):
        self.port = port            # of the simulated node; 0 = nothing plugged in
        self.device = (0x303A, 0x1001, True)
        self.owner = None
        self.opened = 0             # how often the power of the socket was switched on
        self.sessions = 0
        self.log = []
        usb = self

        class SerialHost:
            def __init__(self, baudrate=115200):
                usb._claim(self)
                self.sock, self.number = None, 0

            def session(self):
                usb._check(self)
                if self.sock is None and usb.port and usb.device[2]:
                    self.sock = socket.create_connection(("127.0.0.1", usb.port))
                    self.sock.setblocking(False)
                    usb.sessions += 1
                    self.number = usb.sessions
                elif self.sock is not None and not usb.port:
                    self.sock.close()
                    self.sock, self.number = None, 0
                return self.number

            def info(self):
                usb._check(self)
                vid, pid, ok = usb.device if usb.port else (0, 0, False)
                return {"vid": vid, "pid": pid, "supported": ok, "session": self.number, "dropped": 0, "error": ""}

            def read(self, size=1024):
                usb._check(self)
                try:
                    return (self.sock and self.sock.recv(size)) or None
                except OSError:
                    return None

            def write(self, data):
                usb._check(self)
                return self.sock.send(data[:50]) if self.sock else 0        # small pieces: the rest has to follow

            def deinit(self):
                if usb.owner is self:
                    if self.sock:
                        self.sock.close()
                    usb.owner = None

        class HIDHost:
            def __init__(self):
                usb._claim(self)

            def read(self):
                usb._check(self)

            def dropped(self):
                return 0

            def deinit(self):
                if usb.owner is self:
                    usb.owner = None

        self.SerialHost, self.HIDHost = SerialHost, HIDHost

    def _claim(self, who):
        if self.owner is not None:
            raise OSError("ESP_ERR_INVALID_STATE")
        self.owner = who
        self.opened += 1
        self.log.append(type(who).__name__)

    def _check(self, who):
        if self.owner is not who:
            raise OSError(19)
