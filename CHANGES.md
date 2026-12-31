# Changes

## 0.20.1 (2026-12-31)

- Fix: without a logo of your own the start took about 10 seconds longer, because unpacking the included logo was very slow on the Tab5. Uploading a
  logo stopped the display for as long.

## 0.20.0 (2026-12-31)

- The clock page shows a logo from the first start on: "THE TECHNICIAN" now comes with the program. Your own logo, uploaded on the page System,
  replaces it; if you delete yours, the included one is shown again. The logo can still be hidden.
- Replacing an uploaded logo no longer fails because the old and the new one do not fit into the memory of the Tab5 together.

## 0.19.0 (2026-12-31)

- Web interface: new page Map with the own node, all contacts that have sent a position and the way to them, as on the display. Move it with the
  mouse or a finger, zoom with the wheel, two fingers or the buttons, full screen. The kinds of contacts can be switched off. A tap on a marker shows
  route, last advert and distance. A contact has a button "On the map". The browser loads the map pictures itself, from the same server as the display.
- Phone: the bar at the bottom and the header now stay on the screen on long pages as well.

## 0.18.0 (2026-12-31)

Web interface:

- Node: overview in tiles like on the display (state, battery, radio, histories of the noise floor and of the channel in use, packets, memory). The
  fields of the connection, all values and the settings for messages are folded away; the connection is open while the node is not connected.
- Contacts: a list with a green dot for everybody heard within a day and the star of a favourite. A tap opens the contact with its way, measured
  values, login and all actions, on the PC beside the list.
- Messages: a line for every day, web addresses can be clicked, rare actions (QR code, delete) are in a small menu, so that the name is always visible.
- Phone: the pages are in a bar at the bottom, nothing has to be moved sideways any more. The "back" of the phone returns from a conversation or a
  contact to its list.

## 0.17.1 (2026-12-30)

- The on-screen keyboard and the input line of a conversation end at the same height as the tiles, no longer directly above the line.

## 0.17.0 (2026-12-30)

- New design of the display pages, like the dashboards of Tab5 Home: everything lies on round tiles in a grid, with golden titles and large
  values. Landscape and upright. The clock page stays as it was.
- Chats: channels and direct messages each have a tile of their own, 12 chats at a glance instead of 7. On a USB keyboard, left and right change the tile.
- Node: tiles for state, battery, radio, packets, memory and log, with the history of the noise floor. The buttons are sorted into "Actions"
  and "Setup". A tap on the radio or the noise floor opens the statistics.
- Conversation: the messages use the whole width, all buttons are in one bar at the top.
- Contacts: a green dot for everybody heard within a day. A contact shows its route and last advert in large letters, measured values as well.
- Settings, connection, radio, repeaters, WiFi, QR codes and System use the same tiles, bars and buttons.
- Light colour scheme: own messages and the selected row can be read.
- Large tiles are drawn in strips and long pages in smaller steps, so that touches and the network do not wait. `pc/tests/test_steps.py` estimates the
  duration of every step on the device (costs measured on a Tab5).

## 0.16.0 (2026-12-29)

- GPS receiver of the node: while it is switched on, the own position is read every 15 seconds and moves on the map. Before, it was only read when connecting.
- The page Map says whether the own position comes from GPS, or whether the receiver is still searching.
- New setting "Position in messages" (page Node, "Settings"): off, direct messages or all messages. The position is added to the text, off at first.

## 0.15.1 (2026-12-29)

- Typing on the display: the input line no longer lights up in the colour of its frame with every key, and the keys do not go dark when they change.
- No remains of the messages between the input line and the keyboard.
- The keyboard appears and goes without clearing the whole page, in conversations, the search for contacts and the console. Messages are replaced row by row.

## 0.15.0 (2026-12-29)

- Favourites: star and first place in contacts and direct messages, own filter. Kept by the node.
- WiFi on the display, page System: search, choose, enter the password. Saved only if the connection works.
- Rooms: login with the password, from the contact or from the conversation.
- Measured values of sensors, repeaters and contacts.
- Page Node, "Radio": statistics of the own node with the last 12 hours, and a search for repeaters nearby.
- The way of a message: names of the repeaters, drawn on the map.
- Note when the contact list of the node is full.
- Repeaters, rooms and sensors have the same page for login, status and console.

## 0.14.3 (2026-12-29)

- Status bar: clock, percentage and the other texts are in the middle of the bar, at the same height as the symbols.

## 0.14.2 (2026-12-29)

- Display lock: the key that was touched lights up for a moment, like on the on-screen keyboard.

## 0.14.1 (2026-12-29)

- Status bar: Bluetooth symbol between WiFi and battery. Green = connected to the node, yellow = connecting or searching, grey and crossed out = off.
- Status bar: the symbols keep their places. Before, they moved when the percentage of the battery changed its number of digits.

## 0.14.0 (2026-12-28)

- Node over Bluetooth, as a third way next to the network and the USB socket: search for nodes in reach, choose one and enter its PIN, on the display (page Node,
  "Connection") and in the browser. The Tab5 connects by itself again after an interruption or a restart. Needs tab5-firmware bms7 or later and an up-to-date
  radio chip, see README.
- On the display one can switch between network, USB and Bluetooth.

## 0.13.0 (2026-12-28)

- Browser, page System, "Brightness & volume": sliders for the brightness of the display, its brightness while locked and the volume of the sounds.
- The locked display gets darker 10 seconds after the last touch, or switches off (0 %). A touch makes it bright again.

## 0.12.0 (2026-12-28)

- Display lock: every page except the clock asks for a PIN (4 to 8 digits). Set up in the browser, page System, "Display lock": PIN, minutes without a touch
  until it locks again and goes back to the clock, and whether the clock page shows the latest messages while locked. Off until a PIN is set.

## 0.11.0 (2026-12-28)

- Settings of the node, as in the MeshCore app: page Node, "Settings", on the display and in the browser. Name, position, position in adverts, GPS, Bluetooth PIN,
  clock; radio with the presets of the MeshCore app, TX power, passing on messages; region, path entries, extra confirmations, telemetry; which new contacts the node adds.
  Only what the firmware of the node knows is shown. Radio settings ask before they are changed.
- Keyboard on the display: full stop and comma are also on the page with the digits.

## 0.10.0 (2026-12-28)

- The Tab5 can be used upright. The acceleration sensor tells how it is held, and the picture follows after about half a second. There are two positions:
  landscape as before, and upright with the side at the top that is on the right in landscape. Lying flat the picture stays as it is.
- Upright, the six buttons of the navigation are in two rows of three with the keyboard above them, lists use the whole width and show more entries.
  An open conversation and a text that is being written stay when the Tab5 is turned.

## 0.9.0 (2026-12-28)

- Own messages show how many repeaters have passed them on, on the display and in the browser. Counted for one minute are the repeaters the node hears
  and those before them on the way; there may be more further away. "No repeater heard" appears only in channels and only when it is certain.
- Messages on the display have slightly rounded corners.
- Fixed: "Screen error (clock)" with a node that has no battery (powered by USB only).
- A node at the USB socket that has stopped answering, for example after a restart of the Tab5, is started again by switching its power off and on.

## 0.8.0 (2026-12-28)

- Manage repeaters by radio: page Contacts, open a repeater, "Manage". Login with the password of the repeater, status (battery, running time, radio and packet
  figures) and a console for its commands, on the display and in the browser. The password is not stored.
- Answers of a repeater to commands no longer appear as chat messages.
- Browser: no empty bar is left on the page after closing the window with a QR code.

## 0.7.0 (2026-12-27)

- Node at the USB-A socket: a MeshCore node with the companion firmware for USB can be plugged directly into the Tab5, no network needed for it.
  Page Node in the browser, "Connected by". Needs tab5-firmware bms6. A USB keyboard cannot be used at the same time.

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
