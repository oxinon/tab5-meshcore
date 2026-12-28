"""
Who uses the USB-A socket of the Tab5: the keyboard (usb_keyboard.py) or a MeshCore node (mesh_link.UsbLink). The firmware
allows only one of them at a time and no USB hub.

The serial port stays open for as long as the node is set to USB: closing it switches the power of the socket off, and a node
without a battery would start again with every new attempt to connect.
"""

try:
    import usbhost
except ImportError:
    usbhost = None

NODE = [False]                  # True: the socket belongs to the node, the keyboard driver lets go of it
_port = None


def supported():
    """The firmware can talk to a node at the USB socket (tab5-firmware bms6 or later)."""
    return hasattr(usbhost, "SerialHost")


def open_serial():
    """-> SerialHost; OSError as long as the keyboard driver still has the socket"""
    global _port
    NODE[0] = True
    if _port is None:
        _port = usbhost.SerialHost(115200)
    return _port


def power_off():
    """Takes the power off the socket for a node that has stopped answering; the next open_serial() switches it on again."""
    release()
    NODE[0] = True                                  # still belongs to the node, not to the keyboard


def release():
    """Gives the socket back to the keyboard."""
    global _port
    if _port is not None:
        try:
            _port.deinit()
        except OSError as e:
            print("USB socket:", repr(e))
            return                                  # still taken: next try with the next call
        _port = None
    NODE[0] = False
