"""
Reads a QR code with the camera of the Tab5 (modules "camera" and "image" of the firmware) and shows the picture meanwhile.

The camera is only on while scan() runs, and no picture is kept. Measured on the device: a small picture (320 x 240) is taken and
shown in 33 ms; searching it takes 35 ms, or 130 ms with a code in view; a large one (640 x 480) 145 or 240 ms, and more if several
things look like a code. So the small picture runs on and is searched now and then, a large one (for codes that are small or far
away) only about once a second, and after a slow search the picture gets its turn first. The searches are single calls that cannot
be divided: here (and only here) the loop is held up for longer than 20 ms.
"""

import hal

try:
    import camera
except ImportError:
    camera = None

W, H = 320, 240
PAUSE_MS, PAUSE_LARGE_MS = 80, 800      # at least this long between two searches
MAX_MS = 120000
_ON = [False]                   # the camera is in use


def _search(frame, found):
    """-> (found() has accepted a code, ms)"""
    t = hal.ticks_ms()
    codes = frame.find_qrcodes()
    took = hal.ticks_diff(hal.ticks_ms(), t)
    for code in codes:
        try:
            text = str(code.payload())
        except UnicodeError:                        # somebody else's code with other data
            continue
        if found(text):
            return True, took
    return False, took


async def scan(lcd, place, alive, visible, found):
    """Until found(text) returns True or alive() is False. The picture is only drawn while visible(), at place() -> (x, y). -> "" or the reason for the end"""
    if camera is None:
        return "No camera"
    while _ON[0]:                                   # an earlier scan is just ending
        await hal.sleep_ms(20)
    if not alive():
        return ""
    _ON[0] = True
    start = hal.ticks_ms()
    try:
        camera.init(pixformat=camera.RGB565, framesize=camera.FRAME_QVGA)
        camera.set_hmirror(True)                    # like a mirror; the search also finds mirrored codes
        small, large = camera.snapshot(), None
        t_small = start
        t_large = hal.ticks_add(start, PAUSE_LARGE_MS)
        while alive():
            now = hal.ticks_ms()
            if hal.ticks_diff(now, start) > MAX_MS:
                return "Switched off after 2 minutes"
            if visible():
                x, y = place()                      # the Tab5 may have been turned
                lcd.show(small, x, y, W, H)
            await hal.sleep_ms(5)
            if not alive():
                break
            now = hal.ticks_ms()
            if hal.ticks_diff(now, t_large) >= 0:
                camera.set_framesize(camera.FRAME_VGA)
                if large is None:
                    large = camera.snapshot()
                else:
                    camera.snapshot(into=large)
                camera.set_framesize(camera.FRAME_QVGA)
                hit, took = _search(large, found)
                t_large = t_small = hal.ticks_add(hal.ticks_ms(), max(PAUSE_MS, took * 3 // 2))
                t_large = hal.ticks_add(t_large, PAUSE_LARGE_MS)
            elif hal.ticks_diff(now, t_small) >= 0:
                hit, took = _search(small, found)
                t_small = hal.ticks_add(hal.ticks_ms(), max(PAUSE_MS, took * 3 // 2))
            else:
                hit = False
            if hit:
                return ""
            await hal.sleep_ms(5)
            if alive():
                camera.snapshot(into=small)
        return ""
    except Exception as e:
        print("scanner:", repr(e))
        return "The camera does not work ({})".format(e)
    finally:
        try:
            camera.deinit()
        except Exception as e:
            print("scanner:", repr(e))
        _ON[0] = False
