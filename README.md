# Tab5 MeshCore

MeshCore messenger for the M5Stack Tab5 (1280×720, touch, landscape or upright): channels and direct messages over a MeshCore node in the home
network, with an on-screen keyboard. Operated on the display and through a web interface.

| | |
|---|---|
| ![Clock page with node state and latest messages](docs/clock.png) | ![Conversation with on-screen keyboard](docs/writing.png) |
| ![Channels and direct messages](docs/chats.png) | ![Node](docs/node.png) |
| ![Contacts](docs/contacts.png) | ![QR code of a channel](docs/channel.png) |
| ![Settings of the node](docs/settings.png) | ![Display lock with keypad](docs/lock.png) |
| ![Radio of the node with its history](docs/radio.png) | ![WiFi on the display](docs/wifi.png) |
| ![Map](docs/map.png) | ![Upright: clock page and conversation](docs/upright.png) |
| ![Web interface: messages, PC and phone](docs/web-messages.png) | ![Web interface: contacts, PC and phone](docs/web-contacts.png) |
| ![Web interface: map with the way to a contact](docs/web-map.png) | |

(Pictures from the simulated node, all names are made up.)

The Tab5 has no LoRa radio of its own. It talks to a [MeshCore](https://github.com/meshcore-dev/MeshCore) node with the **WiFi companion
firmware** (used with a Heltec V4) over TCP, port 5000, or with the **USB companion firmware** at the USB-A socket, or over **Bluetooth**, with the same protocol
as the MeshCore apps. This is a private project, not an
official one of MeshCore or M5Stack.

## What it can do

- **Chats:** all channels of the node and direct messages, unread counter, mentions, history (last 100 messages per chat).
- **Writing:** keyboard on the display (German or US layout, with ä ö ü ß) or in the browser. Direct messages show whether they were
  delivered, by which route and how fast, and how many repeaters in reach have passed it on; what was not confirmed can be sent again. Tap a channel message to answer its sender.
- **Landscape or upright:** turn the Tab5, the picture follows. Upright, the side is at the top that is on the right in landscape.
- **USB keyboard:** plug it into the USB-A socket and write, see below.
- **Channels:** create a channel in the list of chats, private with a random key or open by its name. The QR code to join it with the MeshCore
  app is shown afterwards and at any time with the button "QR code" in the channel. It contains the key of the channel.
- **Join a channel:** "+ Channel", then "Scan a QR code" reads the code of a channel with the camera of the Tab5. The camera is only on while
  this page is open, and no picture is stored.
- **Delete a channel:** button "Delete" next to "QR code" in the channel; its key and its messages are gone then.
- **Share and add contacts:** on the page Contacts, "My QR" shows your own contact as a QR code, and "+ Contact" adds somebody else's with the
  camera. In the browser a contact is added with its link.
- **Own position by GPS:** switch on "GPS receiver" in the settings of the node, if it has one. The marker on the map then follows it. "Position in adverts" shares it
  with every advert. "Position in messages" adds it to the text of direct messages or of all messages, like "(52.52000, 13.40500)", off at first.
- **Map:** your node and all contacts that send a position. A tap on a marker shows name, route and distance, a tap on the map moves there.
  The map is [TopPlusOpen](https://gdz.bkg.bund.de/index.php/default/wms-topplusopen-wms-topplus-open.html) of the BKG, © BKG (2026),
  [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), [data sources](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_topplusopen.html).
  It is loaded from the internet while the page Map is open, so the server of the BKG sees which area is shown. Nothing else is sent.
  The web interface has the same map; there the browser loads the pictures, not the Tab5.
- **Contacts:** search, filter by type, start a conversation, reset the route, delete. A note appears when the list of the node is full.
- **Favourites:** open a contact, then "Favourite". They have a star and come first in the contacts and among the direct messages. The node keeps the mark, so
  the MeshCore app sees it too, and a favourite never has to make room for a new contact.
- **Measured values** (telemetry) of sensors, repeaters and people: battery, temperature, position and so on, asked for by radio with "Values". People have to
  allow it in the settings of their node; log in to repeaters, rooms and sensors first.
- **The way of a message:** the repeaters on the way to a contact by name, and drawn on the map. The node only knows the first byte or bytes of their keys:
  a "?" means that several repeaters fit, a yellow line leaves out one without a known position.
- **Rooms:** log in with the password of the room, then read and write as in a conversation. Whoever may only read is told so.
- **Manage repeaters by radio** (rooms and sensors too): open a repeater on the page Contacts, then "Manage". After the login with its password you get its status (battery,
  running time, noise, airtime, packets), buttons for neighbours, advert, clock and restart, and a console for all its
  [commands](https://github.com/meshcore-dev/MeshCore/blob/main/docs/cli_commands.md). The password is not stored; the repeater remembers the node.
- **Radio:** page Node, "Details" on the tile Radio: noise floor, airtime, packets and errors of your own node, with the history of the last 12 hours, and a search for
  repeaters, rooms and sensors in direct reach with the signal in both directions.
- **WiFi on the display:** page System, "WiFi": search for networks, tap one, enter its password. The new network is only saved when the connection stands,
  otherwise the Tab5 goes back to the old one.
- **Node:** battery, adverts, trace, restart. "Settings" changes the node as the MeshCore app does: name, position, radio (with presets), TX power, region,
  contacts, telemetry, Bluetooth PIN, on the display and in the browser. In the browser also: create and delete channels,
  command line of the node (firmware 1.18 or later).
- **Display lock:** in the browser, page System, set a PIN and after how many minutes without a touch the display locks. It then goes back to the clock,
  which stays visible without the PIN; the latest messages on it are hidden while locked, unless you allow them. It is also locked after every start.
  PIN forgotten: set a new one in the browser. The lock protects the display only: over USB everything on the Tab5 can be read.
- **Brightness and volume:** sliders in the browser, page System. The locked display gets darker after 10 seconds or switches off; a touch makes it
  bright again.
- **Sound** for direct messages and mentions. Clock page with a logo (one is included, your own can be uploaded on the page System), the state of the node and the latest messages (a tap
  opens the conversation). System page with network, login, certificate, logo and time.

## Good to know

- **A node serves only one network client.** While the Tab5 is connected, the PC chat cannot be, and the other way round. If two clients
  throw each other out, the Tab5 pauses for a minute. The phone app over Bluetooth works in parallel,
  unless the Tab5 itself is connected over Bluetooth.
- The node hands out each message once. What the Tab5 has fetched, the PC chat no longer gets.
- Messages are stored **without encryption** on the Tab5 (`/flash/messages.jsonl`).
- The fonts of the display have no emojis and only draw umlauts by a trick; common emojis become `:)` or `(+1)`, others `(*)`.
  The web interface shows everything.

## USB keyboard

A simple keyboard (or the receiver of a wireless one) works directly at the USB-A socket, not behind a USB hub. Some gaming keyboards and
keyboards with a built-in hub do not. The page System shows whether a keyboard was found. The layout (German or US) is set on the page
Node in the browser, together with that of the on-screen keyboard.

| Key | Effect |
|---|---|
| F1 to F6 | Clock, Chats, Contacts, Map, Node, System |
| Arrows, Page up/down | choose a chat or contact; scroll in a conversation |
| Enter | open, send, create |
| Esc | back |
| Ctrl + Backspace | delete a word |
| Tab | private or open, for a new channel |
| Arrows, + and -, Home | move and zoom the map, show the own node |

In a conversation and in the search for contacts simply start typing.

## Node at the USB socket

A node with the companion firmware for USB can be plugged directly into the USB-A socket of the Tab5, with a data cable and without a USB hub.
On the page Node in the browser set "Connected by" to the USB-A socket. This needs [tab5-firmware](https://github.com/oxinon/tab5-firmware)
bms6 or later. The Tab5 supplies the node with power. The socket serves either the node or a keyboard, not both.

## Node over Bluetooth

For a node with the Bluetooth companion firmware, for example on the way, without WiFi and cable. On the display: page Node, "Connection", "Search Bluetooth", tap the
node and enter its PIN. In the browser: page Node, "Connected by". The PIN is on the display of the node or set in its settings; a fixed PIN is better, otherwise
the node has a new one after every restart. After that the Tab5 connects by itself.

- Only one device at a time can use the Bluetooth of a node: disconnect the phone app first, otherwise the search does not find the node.
- The PIN is stored on the Tab5, not encrypted. The connection is encrypted; the pairing ("LE legacy") could be broken by somebody who listens at that very moment.
- It needs [tab5-firmware](https://github.com/oxinon/tab5-firmware) bms7 or later, and firmware 2.5.2 or later on the radio chip of the Tab5 (ESP32-C6). Ours came with
  1.4.1, then the page Node says that the chip needs an update.

## Firmware

The Tab5 needs the firmware from **[oxinon/tab5-firmware](https://github.com/oxinon/tab5-firmware)**: UIFlow2 2.5.6 from M5Stack with a few
changes. It has more network connections (56 instead of 10, the web interface and the node share them), an area in the flash from which the
program runs directly, a fix for sound that stopped the USB connection, and no connection to the M5Stack cloud. Download, installation
and updates are described there. Installing it for the first time **erases everything on the Tab5**.

It is built for Tab5 devices whose ESP32-P4 chip has revision 1.x or lower; the installation script checks this.
The original UIFlow2 firmware has not been tried with this program.

## Setting up

1. Install the firmware, see above.
2. On a Linux PC: `pip install --user pyserial mpremote mpy-cross`, connect the Tab5 by USB-C and run `bash copy_to_tab5.sh` (`DRY=1` only
   lists the files). It replaces the program that is on the Tab5; settings, login, certificate and logo are kept.
3. The display shows the web address and the initial password (user `admin`) on startup. Without a known network the Tab5 opens the WiFi
   `Tab5-MeshCore`, the web interface is then at `https://192.168.4.1/`. The default
   password of this WiFi is `tab5mesh12345`. It is public, so change it on the page System.
4. Choose your WiFi on the display (page System, "WiFi") or in the web interface, and there on the page Node the address of the node, or that it is at the USB socket or connected over Bluetooth.

The browser warns about the certificate, because the Tab5 made it itself.

**Together with Tab5 Home** (https://github.com/oxinon/tab5-home, another program of ours for the same device): run `bash copy_to_tab5.sh` in the folder of the project you want. Each keeps its own
settings: Tab5 Home in `/flash/config.json`, Tab5 MeshCore in `/flash/config-meshcore.json`. On the first start Tab5 MeshCore takes the network
settings and colours from `config.json`, but never writes that file. Login, certificate and logo are shared by both.

## On the PC

```bash
python3 pc/fake_node.py 5000                              # simulated node with some messages, answers
python3 pc/run_pc.py --port 8112 --https-port 8452 --data /tmp/tab5-meshcore      # web interface; node address 127.0.0.1
M5_PIL=1 python3 pc/screens_demo.py /tmp/screens          # pictures of all display pages (--upright: held upright)
```

Checks, all four must pass:

```bash
python3 -m pytest pc/tests -q
bash pc/mpy_flow.sh                                       # under real MicroPython, ends with OK
python3 pc/web_flow.py                                    # in a browser (playwright, chromium), ends with OK
DRY=1 bash copy_to_tab5.sh
```

## Licence

MIT, see [LICENSE](LICENSE). The fonts of the web interface have their own licences, which are next to them. The "THE TECHNICIAN" and
oxinon.com logos are not covered by the MIT licence; please replace them if you publish your own version.
