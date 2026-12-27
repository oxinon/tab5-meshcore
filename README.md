# Tab5 MeshCore

MeshCore messenger for the M5Stack Tab5 (1280×720, touch): channels and direct messages over a MeshCore node in the home
network, with an on-screen keyboard. Operated on the display and through a web interface.

| | |
|---|---|
| ![Clock page with node state and latest messages](docs/clock.png) | ![Conversation with on-screen keyboard](docs/writing.png) |
| ![Contacts](docs/contacts.png) | ![Node](docs/node.png) |

(Pictures from the simulated node, all names are made up.)

The Tab5 has no LoRa radio of its own. It talks to a [MeshCore](https://github.com/meshcore-dev/MeshCore) node with the **WiFi companion
firmware** (used with a Heltec V4) over TCP, port 5000, with the same protocol as the MeshCore apps. This is a private project, not an
official one of MeshCore or M5Stack.

## What it can do

- **Chats:** all channels of the node and direct messages, unread counter, mentions, history (last 100 messages per chat).
- **Writing:** keyboard on the display (German or US layout, with ä ö ü ß) or in the browser. Direct messages show whether they were
  delivered, by which route and how fast; what was not confirmed can be sent again. Tap a channel message to answer its sender.
- **Contacts:** search, filter by type, start a conversation, reset the route, delete.
- **Node:** battery, radio settings, adverts, trace, restart. In the browser also: create and delete channels, name, TX power, region,
  command line of the node (firmware 1.18 or later).
- **Sound** for direct messages and mentions. Clock page with your logo, the state of the node and the latest messages (a tap
  opens the conversation). System page with network, login, certificate, logo and time.

## Good to know

- **A node serves only one network client.** While the Tab5 is connected, the PC chat cannot be, and the other way round. If two clients
  throw each other out, the Tab5 pauses for a minute. The phone app over Bluetooth works in parallel.
- The node hands out each message once. What the Tab5 has fetched, the PC chat no longer gets.
- Messages are stored **without encryption** on the Tab5 (`/flash/messages.jsonl`).
- The fonts of the display have no emojis and only draw umlauts by a trick; common emojis become `:)` or `(+1)`, others `(*)`.
  The web interface shows everything.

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
4. In the web interface enter your WiFi, and the address of the node on the page Node.

The browser warns about the certificate, because the Tab5 made it itself.

**Together with Tab5 Home** (another program of ours for the same device, not published): run `bash copy_to_tab5.sh` in the folder of the project you want. Each keeps its own
settings: Tab5 Home in `/flash/config.json`, Tab5 MeshCore in `/flash/config-meshcore.json`. On the first start Tab5 MeshCore takes the network
settings and colours from `config.json`, but never writes that file. Login, certificate and logo are shared by both.

## On the PC

```bash
python3 pc/fake_node.py 5000                              # simulated node with some messages, answers
python3 pc/run_pc.py --port 8112 --https-port 8452 --data /tmp/tab5-meshcore      # web interface; node address 127.0.0.1
M5_PIL=1 python3 pc/screens_demo.py /tmp/screens          # pictures of all display pages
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
