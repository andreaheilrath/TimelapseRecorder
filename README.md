# Zeitmaschine

A timelapse installation for festivals. A camera takes a picture every few
seconds, a display shows the recordings, and visitors turn time forward and
back with five arcade buttons. Runs on a Raspberry Pi 4.

![](imgs/Zeitmaschine_Render.png)

## Hardware

- Raspberry Pi 4 with SD card, micro-HDMI-to-HDMI cable and power supply
- USB camera with OV2710 (2 MP), e.g.
  [Heaveant USB camera module](https://www.amazon.de/Heaveant-Kameramodul-USB-Kameramodul-Weitwinkelobjektiv-OV2710-Chip/dp/B08N1L3P3X)
- Light and holder for the camera, e.g.
  [LogiLink AA0150 LED ring light](https://www.amazon.de/LogiLink-AA0150-Smartphone-3-Farbmodi-professionelle-Schwarz/dp/B09993B2PS)
- Five arcade buttons, e.g.
  [Arcade Button 44 mm](https://www.berrybase.de/arcade-button-44mm-beleuchtet-led-12v-dc)

3D model of the build: [hardware/Zeitmaschine.f3d](hardware/Zeitmaschine.f3d),
camera holder: [hardware/Kamerahaltung.stl](hardware/Kamerahaltung.stl).

Plug the **camera** into a USB 2.0 port (black), not USB 3.0 (blue).

### Wiring the buttons

Each button sits between a GPIO pin and GND. No resistors needed, the Pi
switches on the pull-up itself.

| Button | Function | GPIO | Keyboard key |
| --- | --- | --- | --- |
| ◀◀ | time back | 2 | a |
| ▶/❚❚ | play/pause | 3 | s |
| ▶▶ | time forward | 4 | d |
| \|◀ | previous scene | 17 | q |
| ▶\| | next scene | 18 | e |

![](imgs/GPIO-Pinout-Diagram.png)

`./zm install` writes the pins into `/boot/firmware/config.txt` itself. If
▶| does not respond, the button may be on GPIO 27: set `NEXT_GPIO=27` at
the top of `zm` and run `./zm install` again.

### Wiring the clock (optional)

With a DS3231 module the Pi knows the time after a power cut, without
internet. No button has to move. Connect it while the Pi has no power:

| Clock | Cable | Pi |
| --- | --- | --- |
| VCC | red | pin 17 (3.3 V, not 5 V) |
| SDA | black | pin 16 (GPIO 23) |
| SCL | brown | pin 18 (GPIO 24) |
| GND | white | pin 20 |

Do not use the small module that plugs straight onto the header: it covers
the buttons' pins 2, 3 and 4. `./zm install` and a reboot set the clock
up; the first phone that opens the web interface, or the internet, sets
its time.

What the buttons do in detail: [docs/interaction.md](docs/interaction.md).

## Setup

Needs Raspberry Pi OS **Trixie, 64-bit** on a fresh SD card.

1. Flash the card on the Mac with **Raspberry Pi Imager**:
   - Device: Raspberry Pi 4
   - OS: Raspberry Pi OS (64-bit), desktop version, Trixie
   - Settings: user `xstage`, hostname `zeitmaschine`, Wi-Fi,
     time zone `Europe/Berlin`, SSH on
2. Put the card in the Pi, boot it, log in over SSH and install (needs
   internet):
   ```bash
   ssh xstage@zeitmaschine.local
   sudo apt update && sudo apt install -y git
   git clone https://github.com/andreaheilrath/TimelapseRecorder.git ~/TimelapseRecorder
   cd ~/TimelapseRecorder
   ./zm install
   sudo reboot
   ```

After the reboot the Zeitmaschine runs full screen. Everything else goes
through the service mode and the web interface.

## Service mode

**Hold |◀ and ▶| together for 5 s.** At once a ring appears with
„Servicemodus – weiter halten“ (keep holding), and below it a large hint
that the ring can be turned off for a festival in the web interface under
System → Player. Do that before a festival, so visitors watching don't
learn the way in: the menu then opens after the same 5 s, with nothing
shown before.

The top shows the status: version, free space, Wi-Fi and address,
recorder, last capture, last error and last action, and the time while
it is unconfirmed. Below is the menu:

- ◀◀ / ▶▶ select, ▶/❚❚ opens
- |◀ or ▶| closes, as do 2 min without input
- in the submenu |◀ or ▶| go back to the menu

| Entry | What it does |
| --- | --- |
| Kamera ausrichten | camera image full screen, refreshed about once a second |
| WLAN & Weboberfläche | opens a submenu with the entries below and „Zurück“ |
| → Adresse & QR-Codes | network name, address, QR code to the web interface; on the hotspot also password and a QR code to join, and whether it came on by itself at boot |
| → Zum Hotspot wechseln / Zum bekannten WLAN wechseln | switches between the Pi's own Wi-Fi „Zeitmaschine“ and the known networks; the entry says which way |
| → Hotspot-WLAN-Passwort neu | new hotspot password; shown only while the hotspot runs |
| Tastentest | shows every button pressed |
| Neue Live-Szene | starts a new recording right away |
| Update | updates to the newest `main` from GitHub, as `./zm update`; needs internet, recording pauses briefly, rolls back by itself if the new version does not run |
| Pi neu starten, Herunterfahren | reboot, shut down |
| Desktop | switches to the desktop (back: hold 5 s again) |

Actions ask first; „Abbrechen“ (cancel) is preselected.

## Web interface

Open `http://<host name>.local/` in the phone's browser, e.g.
`http://zeitmaschine.local/`: the same link on the hotspot and on any
other Wi-Fi. The service mode shows it under „WLAN & Weboberfläche“ → „Adresse & QR-Codes“, as text and as the
QR code „Webinterface öffnen“, with the IP address below for a phone that
cannot resolve the name.

Without another Wi-Fi: choose „WLAN & Weboberfläche“ → „Zum Hotspot wechseln“ in the service mode and
scan the QR code „WLAN verbinden“ with the phone, then the QR code
„Webinterface öffnen“, or open `http://<host name>.local/`. A Pi that
boots where it cannot join a known Wi-Fi opens the hotspot by itself
after 18–60 s, for that boot only
([operations.md](docs/operations.md#wi-fi-and-hotspot)).

There you can start, pause and stop the recording, sort and name scenes,
aim the camera and turn its picture upright, turn the picture on a screen
mounted upright or upside down, set the overlay, and reboot or shut down
the Pi.

**A new Wi-Fi without keyboard:** on the hotspot, the System page's
„WLAN wechseln“ takes a Wi-Fi's name and password from the phone and
switches the Pi to it. If that fails (wrong password, Wi-Fi not there),
the hotspot is back after about a minute and the page says why
([operations.md](docs/operations.md#wi-fi-and-hotspot)).

**No login:** anyone on the same Wi-Fi can control everything. On the
hotspot, only the Wi-Fi password protects it.

## More

- Running it over SSH (scenes, `config.toml`, desktop, Wi-Fi, update and
  rollback, importing old pictures, troubleshooting):
  [docs/operations.md](docs/operations.md)
- Development on the Mac: [docs/development.md](docs/development.md)
- First run on the Pi: [docs/pi-checklist.md](docs/pi-checklist.md)
- How the data is stored: [docs/data-format.md](docs/data-format.md)
