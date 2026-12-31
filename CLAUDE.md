# Notes for Claude (Tab5 MeshCore)

MeshCore messenger on the M5Stack Tab5. The system part (network, web server, login, display) is shared with our other Tab5 programs, the behaviour
of the messenger follows our MeshCore chat for the PC. Firmware: https://github.com/oxinon/tab5-firmware

## Structure

- `mesh_proto.py`: protocol, only bytes in and out. `mesh_link.py`: connection over TCP, USB or Bluetooth, one command at a time. `mesh.py`: sessions, channels, contacts,
  messages, actions (return `(ok, text)`). `repeater.py`: requests by radio, one at a time: login, status and console of repeaters, rooms and sensors (`MANAGED`), measured values of any contact.
  `node_settings.py`: settings of the node, one table for display and browser; a new setting is one line there plus reading and writing it.
  `mesh_store.py`: messages in memory and in `messages.jsonl`. `mesh_text.py`: decoding, umlauts, wrapping.
- `app.py`: settings, API. `app_screens.py`: pages `chats`, `contacts`, `map`, `node`. `keyboard.py`: on-screen keyboard.
- `posture.py`: landscape or upright, from the acceleration sensor (`hal.accel`). `screens.turn` then sets all places on the screen in
  `screens._arrange`, `app_screens.arrange` and `keyboard.arrange`. No fixed coordinates in the pages: every new place goes there, for both positions.
- Design like Tab5 Home: tiles (`_card`, grid `_cell`), bar with Back on sub-pages (`_head`), lists (`_rows_card`, `_row_bg`), large values (`_big`).
  What lies on a tile gets `bg=CARD`, input lines `on=CARD`. The fonts of the device are 27, 44 and 52 px high (small, medium, large): fields must not overlap.
  `_card`, `_head`, `_para` are generators (`yield from`): large areas in strips (`_strips`). `pc/tests/test_steps.py` finds steps that take too long.
- `display_lock.py`: PIN for all pages except the clock. Every change of the page in `main.display_task` goes through `go()`, which asks `gate()`.
- `logo.py`: the user's own logo is `/flash/logo.bmp`, without it `web/default-logo.lgp` is shown (packed, 14 KB; stays unpacked in memory, a BMP takes 264 KB of the flash).
- `levels.py`: brightness (also while locked) and volume; `apply()` in the loop of `main.display_task`.
- `ble_port.py`: Bluetooth (search, pairing with the PIN, connection to a node), used by `mesh_link.BleLink`. Events only remember, the loop does the rest.
  `pc/fake_bluetooth.py` is the radio for tests. The PIN is in `SECRET_KEYS`, no answer contains it.
- `wifi_page.py`: WiFi on the display (page System). `wifi_manager.scan` (in a thread, the firmware blocks) and `join` (saves only what works); while
  `wifi_manager.BUSY` is set, `main.net_task` leaves the network alone. The password is never logged and never part of an answer.
- Favourites are bit 0 of the flags of a contact on the node; the other bits are permissions, `Mesh.set_favourite` reads them again before writing.
- `usb_port.py`: who uses the USB-A socket, the node (`mesh_link.UsbLink`) or the keyboard. Only one of them at a time.
- `usb_keyboard.py`: keys of a USB keyboard (module `usbhost` of the firmware) into `KEYS`, handled by `screens.key` / `app_screens.key`.
  `qr.py`: QR codes, drawn on the display and sent to the browser (`web/static/share.js`).
  `tiles.py`: positions and map tiles (one TLS connection, small pieces, only while the page Map wants them); drawing one takes about 24 ms.
  `scanner.py`: reads QR codes with the camera; the only place where the loop may be held up longer (a search takes up to about 240 ms, only while the page is open).
- `web/chat.html` + `static/chat.js`, `web/contacts.html`, `web/node.html`, `web/map.html` + `static/map.js` (drawn on a canvas, data from `/api/map`); German in `lang/de-app.js` (`T`: pages, `S`: texts of the server).
  `static/mesh.css`: tiles (`.ntile`), rows, list and open entry (`.split`, opened and closed with `openView`/`closeView`, so that "back" works on the phone).
- `pc/fake_node.py`: simulated node for all tests. All other modules are system.
- Changed in the system part compared with Tab5 Home: `screens.status_bar` shows `app.bar_note()`, `screens.resumable()` (pages whose refresh may
  be interrupted without a complete redraw, for typing), the bar with the pages in narrow windows (`v2-tabs`), routes of the messenger in `RAW` of `i18n.js` (messages are never translated).

## Rules

- **Everything in the repository is written in English.** Exceptions: the German language files and test texts with umlauts.
- The repository is public: no real names, addresses, passwords or pictures with real messages.
- One asyncio loop: **nothing blocks longer than ~20 ms**. Drawing is a generator with `yield`. Imports at module level.
- Nothing may flash: write over the old picture at the same place, clear only what stays free. The on-screen keyboard comes and goes through `_foot`, input lines
  are `_field`. `pc/tests/test_drawing.py` compares step-by-step drawing with the complete page, pixel by pixel.
- Pages draw only what differs from `DRAWN`. Touches never wait for the node: put the coroutine into `app.JOBS` (`_run`).
- `msg` in answers is translated in the browser, `text` is not (keys, answers of the command line).
- Texts from the mesh are foreign input: `mesh_text.clean`, in the browser `esc()` and `data-noi18n`.
- `/api/data` is readable without login: no messages, names or addresses there. Channel keys only on request (admin).
- New settings go into `DEFAULT_CONFIG` first, with range checks.
- After every change the four checks in `README.md`, look at the pictures (also with `--upright`). Version in `app_info.py`, changes in `CHANGES.md`.

## Node and device

- **Never connect to the real node for a test without asking:** it serves one client, a second one throws out the running chat, and messages
  that were fetched are gone from the node.
- Installing on a Tab5 needs the user's permission. Our settings are in
  `config-meshcore.json`; `config.json` belongs to Tab5 Home and is only read. Never overwrite either, nor `auth.json`, `tls/`,
  `logo.bmp`, `messages.jsonl` without asking.
