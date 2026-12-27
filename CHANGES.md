# Changes

## 0.6.0 (2026-12-27)

- New page Map (not part of the automatic change of pages): the own node and the contacts that have sent a position, on the map TopPlusOpen of the BKG. A tap shows name, route, last advert
  and distance; zoom and move by touch or with a USB keyboard. Tiles are only loaded while the page is open and are kept in memory.

## 0.5.0 (2026-12-27)

- Contacts can be added by their QR code: page Contacts, "+ Contact" reads it with the camera; in the browser with the link of the contact.
- "My QR" on the page Contacts shows the own contact as a QR code for the MeshCore app, "My QR code" in the browser.
- QR codes up to 213 bytes, for names with many umlauts or emoji.

## 0.4.0 (2026-12-27)

- Join a channel by its QR code: "+ Channel", then "Scan a QR code" reads it with the camera of the Tab5. The name is shown first, the channel is
  only added after a tap. The camera is only on while this page is open, and no picture is stored.
- Channels can be deleted in the conversation, next to "QR code": on the display with a second tap, in the browser with a question.

## 0.3.0 (2026-12-27)

- USB keyboard at the USB-A socket: writing, sending, choosing chats and contacts, changing pages. German and US layout, dead keys, repetition.
- New channels can be created in the list of chats, on the display and in the browser: private with a random key, or open by their name.
- QR code of a channel for the MeshCore app, after creating it and with the button "QR code" in the channel.
- A channel that already exists on the node is not created a second time.

## 0.2.1 (2026-12-27)

- First public version. All comments and messages of the scripts in English, MIT licence, pictures and a section about the firmware in the README.
- The settings of the access point are taken over from `config.json` unchanged.

## 0.2.0 (2026-12-27)

- Clock page: the AI status and AI text are replaced by the node (state, battery, contacts) and the three latest messages. A tap opens the
  page Node or the conversation. The setting for the AI source is gone.

## 0.1.0 (2026-12-27)

- First version: chats, contacts and node on the display and in the web interface, on-screen keyboard, clock and system pages from Tab5 Home 0.10.2.
- Own settings file `config-meshcore.json`; the settings of Tab5 Home on the same Tab5 stay untouched.
- Installed on a Tab5: starts, WiFi and web interface work.
