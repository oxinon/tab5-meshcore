"""
Try Tab5 MeshCore on the PC -- without a Tab5 (web interface, application, display as picture files).

  python3 pc/run_pc.py [--port 8102] [--https-port 8443] [--data /tmp/tab5-meshcore] [--screens /tmp/screens]

  --data      data folder (instead of /flash): config-meshcore.json, auth.json, tls/, logo.bmp
  --screens   save the display pages as PPM every 10 s (to look at them on the PC)

Web interface: http://127.0.0.1:<port>/  (or https://127.0.0.1:<https-port>/, a certificate is made)
The initial password is in the output (on the device it is on the display).
"""

import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.join(_here, "..")
sys.path.insert(0, _root)
sys.path.insert(0, _here)              # pc/M5.py replaces the M5 module of the firmware

import asyncio


def _arg(name, default):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


PORT = int(_arg("--port", "8102"))
HTTPS_PORT = int(_arg("--https-port", "8443"))
SCREENS = _arg("--screens", "")

import app_info  # noqa: E402

DATA = _arg("--data", "/tmp/" + app_info.SLUG)
os.makedirs(DATA, exist_ok=True)

import config_store  # noqa: E402
config_store.set_data_dir(DATA)
import logo  # noqa: E402
logo.use_data_dir()
import hal  # noqa: E402
import live_state  # noqa: E402
import ntp_clock  # noqa: E402
ntp_clock._source = "pc"       # the time of the PC counts as set
ntp_clock._ntp_ok = True
import eth  # noqa: E402
eth._state.update(enabled=True, present=True, link=True, ip="192.168.10.42", netmask="255.255.255.0",
                  gateway="192.168.10.1", dns="192.168.10.1", mac="02:00:00:12:34:56", msg="OK", driver="simulated")

import app  # noqa: E402
import perf  # noqa: E402
import webserver  # noqa: E402


def _pc_cert():
    """Certificate for running on the PC (PEM) in <data>/tls if there is none."""
    if os.path.exists(DATA + "/tls/cert.pem"):
        return
    try:
        sys.path.insert(0, os.path.join(_root, "tools"))
        import make_cert
        make_cert.main(["--ip", "127.0.0.1", "--name", "localhost", "--out", DATA + "/tls"])
    except Exception as e:
        print("no certificate for the PC start:", repr(e))


async def screen_dump(cfg):
    """Save all display pages as PPM regularly."""
    import display as disp
    import screens
    import M5
    d = disp.Display()
    d.raise_errors = True
    while True:
        if disp.set_theme((cfg.get("display") or {}).get("theme")):   # like main.py: colour scheme of the settings
            d.clear(disp.BLACK)
        for n in screens.active_screens():
            M5.Lcd.texts = []
            screens.draw_all(d, n, cfg)
            M5.Lcd.save_ppm("{}/{}.ppm".format(SCREENS, n))
            await hal.sleep_ms(0)
        await hal.sleep_ms(10000)


async def main():
    cfg = config_store.load_config()
    ntp_clock.configure(cfg)
    live_state.STATE["net"] = {"mode": "off", "ip": None, "ssid": "", "fallback": False, "lan_ip": "192.168.10.42"}

    def save_now():
        app.to_config(cfg)
        config_store.save_config(cfg)

    app.setup(cfg, save_now)
    webserver.CFG = cfg
    webserver.save_now = save_now
    _pc_cert()
    await webserver.start(PORT, "127.0.0.1", HTTPS_PORT)
    for coro in app.tasks(cfg):
        asyncio.create_task(coro)
    asyncio.create_task(perf.run())
    if SCREENS:
        os.makedirs(SCREENS, exist_ok=True)
        asyncio.create_task(screen_dump(cfg))
    live_state.STATE["booting"] = False
    print("{} {}: http://127.0.0.1:{}/".format(app_info.NAME, app_info.fw_version(), PORT))
    if webserver.HTTPS["active"]:
        print("  HTTPS: https://127.0.0.1:{}/ (http redirects)".format(HTTPS_PORT))
    else:
        print("  HTTPS off:", webserver.HTTPS["msg"])
    import auth
    if auth.initial_password():
        print("  Login: {} / {}".format(auth.user(), auth.initial_password()))
    print("  Data folder:", DATA)
    while True:
        await hal.sleep_ms(10000)
        live_state.uptime_s()


asyncio.run(main())
