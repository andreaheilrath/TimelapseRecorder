# Operations and maintenance

Everything that goes through SSH or the desktop. For day-to-day use, the
service mode and the web interface are enough, see [README](../README.md).

## New live scene over SSH

At the Zeitmaschine, over SSH:

```bash
cd ~/TimelapseRecorder
./zm scene new "Festival 2027" --interval 30
./zm scene list
```

`--interval` is the time between two pictures in seconds (at least 1,
default 30). The new scene is the only live scene from now on; an old live
scene is kept but is no longer live. The recorder starts within about 5 s,
and the player shows the scene first. Whether it is recording:
`./zm status` (line `recorder`).

Guide values for the interval:

- fast movement (people, clouds in the wind): 8–15 s
- normal movement (a room, plants during the day): 15–60 s
- slow (plant growth, a building site): 60–300 s
- very slow, over days and weeks: 300–1800 s

Settings for player and recorder, if needed, are in
`~/zeitmaschine-data/config.toml` (sections `display`, `params`,
`loader`, `keys`, `camera`, `recorder`; a typo stops the start with a
message). Without the file, the defaults apply. What the overlay shows
(title, icon, progress bar, day, hours, minutes) and how long the title
card stands before each scene is set in the web interface under
System → Player; that takes effect without a restart. So is the ring
that shows while |◀ and ▶| are held to open the service mode: turn it off
at a festival, so visitors watching don't learn the way in; the menu
still opens after the same 5 s.

**Turning screen and camera picture:** a screen mounted upright or upside
down is set under System → Player, „Bild auf dem Bildschirm drehen“; a
camera mounted turned on the Recorder page, „Kamerabild drehen“ below the
camera image. Four choices each, 0°, 90°, 180° and 270° clockwise; the
camera's choices show the live picture so turned, so pick the one that
stands upright. The player turns within a few seconds, without a
restart. The pictures are saved as the camera delivers them; the player,
the camera image and the scene pictures in the web interface turn them
alike. „Auf Standard zurücksetzen“ keeps both. `[display] rotation` and
`frame_rotation` in `config.toml` are only the defaults until the phone
sets them.

After changing `config.toml`:

```bash
sudo systemctl restart zeitmaschine-player zeitmaschine-recorder
```

## Desktop and back

Normally the Pi runs in **festival mode**: only player and recorder, no
desktop. The desktop is there for maintenance.

To the desktop, until the next reboot:

- Esc on a connected USB keyboard, or
- choose „Desktop“ in the service mode and confirm.

The player quits and the desktop starts. The recorder keeps recording. The
arcade buttons type nothing on the desktop.

Back to the Zeitmaschine:

- hold |◀ and ▶| together for 5 s (the arcade buttons only: q and e on a
  USB keyboard don't count), or
- the icon „Zeitmaschine starten“ on the desktop (the first time, the file
  manager may ask whether to trust the file), or
- with only a keyboard: Ctrl+Alt+T opens a terminal, then
  `systemctl start zeitmaschine-festival.service` (what the icon runs; no
  password; the same works over SSH); once the Zeitmaschine runs, F1 opens
  the service mode (see below), or
- reboot.

Switch permanently (takes effect now and after every reboot):

```bash
./zm mode desktop     # boots into the desktop from now on
./zm mode festival    # back to the Zeitmaschine
```

`./zm install` sets the start back to festival mode.

### The service mode with a keyboard

A USB keyboard without a mouse can work the service mode:

| Key | Does |
| --- | --- |
| F1 | opens the service mode at once, no holding |
| ↑ or ← | like ◀◀: selection up, „Abbrechen“ in a dialog |
| ↓ or → | like ▶▶: selection down, „Ja“ in a dialog |
| Enter | like Play: opens the entry, confirms the dialog |
| Backspace | closes: cancels a dialog, leaves a page, goes back from the WLAN submenu, closes the menu |
| Esc | switches to the desktop, as before |

While the service mode is closed these keys do nothing, except F1 and Esc.
The key test („Tastentest“) does not show these keys; Backspace leaves it.
The keys mapped in `[keys]` (a/s/d/q/e by default) count as arcade buttons,
also on the Pi: in the key test as in playback. F1 works only while the Zeitmaschine runs, not on the desktop.

### Why the Zeitmaschine runs without a desktop

Against running with the desktop:

- At boot, messages and the taskbar show up before the Zeitmaschine is
  full screen.
- The desktop's compositor sits between player and display and can disturb
  the even frame rate.
- A connected keyboard controls the desktop right away.
- The mouse pointer can become visible.

Expected gains without a desktop, **not measured yet**: no pass through
the compositor, a few hundred MB more RAM for the image cache, less
background load on the CPU.

`./zm bench` on the Pi 4, in both modes (measurement pending):

| Mode | RAM / cache_mb / frames in cache | P1 (1×, dropped frames) | P2 (frames/s at SPUL_MAX) | P2 rewind (frames/s rewinding) |
| --- | --- | --- | --- | --- |
| Festival | _open_ | _open_ | _open_ | _open_ |
| Desktop | _open_ | _open_ | _open_ | _open_ |

In festival mode, start `./zm bench` over SSH: it stops the player,
measures directly on the display and starts the player again afterwards.
In desktop mode no player runs; there, start `./zm bench` in a terminal on
the desktop, not over SSH. Default: 10 min P1, 30 s P2 (`--p1-seconds`,
`--p2-seconds`, `--scene`). Then the bench moves to the end of the scene
and measures rewinding (Z16, line `P2 rewind`); a fresh live scene has no
end to rewind from.

## Wi-Fi and hotspot

The Wi-Fi has two modes:

- **Client:** the Pi connects to known networks as usual, e.g. the one
  entered when flashing. This is how it is after `./zm install`.
- **Hotspot:** the Pi opens its own Wi-Fi „Zeitmaschine“ (WPA2). Its
  address there is always `10.42.0.1`. Phones get their address from the
  Pi. There is no internet on the hotspot.

The web interface has no protection of its own: in client mode, anyone on
the same Wi-Fi can control the Zeitmaschine; on the hotspot, anyone with
the hotspot password.

Switching happens by hand, in the service mode („WLAN & Weboberfläche“) with „Zum Hotspot wechseln“ or „Zum bekannten WLAN wechseln“
or over SSH, with one exception at boot (below):

```bash
./zm wlan hotspot   # hotspot on
./zm wlan client    # hotspot off, back to the known networks
./zm wlan status    # mode now and at next boot, network name, address
```

The chosen mode stays after a reboot. Playback keeps running while
switching. An SSH connection over Wi-Fi drops when switching, but the
switch still finishes. On the hotspot, continue with
`ssh xstage@10.42.0.1`, with the laptop on the Wi-Fi „Zeitmaschine“.

**A new Wi-Fi from the phone:** on the web interface's System page,
„WLAN wechseln“ joins the Zeitmaschine to a Wi-Fi it does not know yet,
without keyboard or SSH. The usual way: join the hotspot by the QR code,
open the web interface, type the Wi-Fi's name (or tap it, if it is
listed) and password, „Verbinden“. A dialog says what comes next, since
the page loses its connection with the switch:

1. A few seconds later the hotspot goes down, and the Pi tries the new
   Wi-Fi for up to 45 s.
2. Joined: the Pi stays in it, also after a reboot (client mode). Put the
   phone into the same Wi-Fi and open `http://<host name>.local/`.
3. Not joined (wrong password, the Wi-Fi not in range, no answer): the
   new profile is deleted and the hotspot is back after about a minute.
   The mode at boot stays as it was before: a hotspot that came up by
   itself at boot stays one for this boot only. Join it again; the System
   page says why it failed, and so does the service mode as „Letzte
   Aktion“. Should the hotspot not come up after three tries, it becomes
   the mode at boot, so NetworkManager keeps trying and a reboot brings
   it.

The list of networks is only NetworkManager's last scan: while the
hotspot runs the Pi hardly scans, so it is often empty or old. Typing the
name always works. A password has 8 to 63 characters without umlauts;
empty means an open Wi-Fi. Wi-Fis that need more than a password (a
sign-in page, WPA3 only, enterprise logins) and hidden Wi-Fis are not
supported. Joining the
same Wi-Fi again, e.g. with a new password, replaces the profile of the
earlier join.

**Hotspot by itself at boot:** a Pi that boots in client mode where it
cannot join a known Wi-Fi opens the hotspot by itself, so nobody arrives
at a festival with a Zeitmaschine they cannot reach. Times count from
NetworkManager's start, a few seconds into the boot:

- No known Wi-Fi in range (two scans, at 5 s and 12 s, find none of the
  saved networks): hotspot at 18 s.
- A known Wi-Fi in range, but not joined (wrong password, a router slow
  to answer): hotspot at 60 s.

This is for this boot only. The mode stored for the next boot stays
client: back home, a reboot joins the home Wi-Fi again. Nothing switches
later on: a Wi-Fi lost while running stays lost, and the hotspot stays
until a reboot or a switch by hand. A switch to the desktop and back does
not run the check again. A Wi-Fi that only comes up later is not joined
this boot either: if the router and the Pi share a power strip, the
router usually needs 1–2 minutes and the Pi is already in the hotspot.
Then either reboot the Pi once the router is up, or pick „Zum bekannten
WLAN wechseln“ in the service mode („WLAN & Weboberfläche“). The same goes for a phone's personal
hotspot as the known Wi-Fi: keep its settings page open while the Pi
boots. A switch by hand while the check is still waiting wins; the check
then leaves the WLAN alone. The service mode („Adresse & QR-Codes“) and the
web interface's System page show „Hotspot (automatisch, kein bekanntes
WLAN gefunden)“ or „Hotspot (automatisch, WLAN nicht erreichbar)“, and
`./zm wlan status` says for example:

```text
wlan:    hotspot now (Zeitmaschine, 10.42.0.1; automatic: no known Wi-Fi found), client at boot
```

A switch by hand („Zum Hotspot wechseln“ or „Zum bekannten WLAN wechseln“, `./zm wlan hotspot|client`) ends the
„automatisch“; `./zm wlan hotspot` then also makes the hotspot the mode
at boot. A Pi stored in hotspot mode is left alone.

**Password:** `./zm install` creates it once at random: 12 characters from
lowercase letters and digits without l, o, 0 and 1, in groups of four
(like `k7mx-p3qa-9vte`). It stays the same, also on every later
`./zm install`. It is shown only in the service mode under „WLAN & Weboberfläche“ → „Adresse & QR-Codes“, as text
and as a QR code; `zm` and the logs never show it. A new password comes
only from „Hotspot-WLAN-Passwort neu“ in the service mode (in the submenu
„WLAN & Weboberfläche“, only while the hotspot runs) or from:

```bash
./zm wlan new-password
```

On the hotspot this kicks out all connected phones; they get back in only
with the new password.

**Wi-Fi off:** Raspberry Pi OS keeps Wi-Fi off until a Wi-Fi country is
set. `./zm install` then stops and says what to do:
`sudo raspi-config` → Localisation Options → WLAN Country, then
`nmcli radio wifi on`. If the hotspot still does not come up, the action
reports „fehlgeschlagen“ (failed) and the Pi stays in client mode, also
after a reboot.

**QR codes:** service mode → „WLAN & Weboberfläche“ → „Adresse & QR-Codes“ shows the QR code „Webinterface
öffnen“ in both modes. In client mode it opens `http://<host name>.local/`,
which stays right when the router hands out a new address; a phone that
cannot resolve the name (some older Androids) uses the small IP address
below the address line. On the hotspot it opens `http://10.42.0.1/`,
which needs no name lookup and always works right after joining, and a
second QR code „WLAN verbinden“ comes first (scan with the phone camera,
the phone joins the hotspot).

**No sign-in popup:** on the hotspot the Pi resolves every name to its
own address. After joining, a phone checks whether there is internet; the
web interface gives each check the answer of the real server, so the
phone thinks it is online and shows no sign-in popup. Other apps get no
internet while the phone is in the hotspot. Open the web interface by the
QR code „Webinterface öffnen“ or at `http://<host name>.local/`. Android
still sees only „limited connectivity“ (its HTTPS check cannot succeed),
so with mobile data on it may keep using mobile data for apps; the
checklist ([pi-checklist.md](pi-checklist.md)) records what the phones
really do. This needs the installed web interface
([web-contract.md](web-contract.md)).

Technical details: the hotspot is the NetworkManager profile
„Zeitmaschine“
(`/etc/NetworkManager/system-connections/zeitmaschine-hotspot.nmconnection`),
the DNS rule is in
`/etc/NetworkManager/dnsmasq-shared.d/zeitmaschine.conf`. Switching is
done by the services `zeitmaschine-wlan@hotspot`, `@client` and
`@new-password`, which run `/usr/local/sbin/zeitmaschine-wlan` as root;
the player may start exactly these three (polkit rule). The profile's
`autoconnect` is the mode at boot. The boot fallback is the service
`zeitmaschine-wlan-boot`, enabled by `./zm install`: it runs
`zeitmaschine-wlan boot` once per boot without holding up the player,
starts the hotspot without touching `autoconnect`, and writes the reason
to `/run/zeitmaschine/wlan-auto` (`no-network` or `not-connected`;
`/run` is empty after every reboot). „WLAN wechseln“ is the service
`zeitmaschine-wlan-join`, which the web interface may start (polkit
rule): the web service writes name and password into
`/run/zeitmaschine-web/wlan-join`, a file only its user may read in its
own folder; `zeitmaschine-wlan join` takes it, deletes it and writes the
profile `zeitmaschine-join-<name in hex>-<uuid>.nmconnection`. Name and
password are never on a command line or in a log. The outcome is in
`/run/zeitmaschine/wlan-join` (`joining`, `connected` or `failed`, the
reason, the name). Hotspot and Wi-Fi run one after the other, not at the
same time: the Pi's Wi-Fi chip (brcmfmac) can be an access point and a
client at once only on one channel, and that is known to be fragile with
NetworkManager. If a switch fails, the reason is in `./zm logs -n 30`,
the boot fallback's and the join's included.

## Web interface

Keep an eye on the Zeitmaschine from the phone and control it: start,
pause and stop the recording, sort and name scenes, aim the camera, reboot
or shut down the Pi.

**Opening:** in the phone's browser `http://<host name>.local/`, port 80,
with the host name chosen when flashing, e.g.
`http://zeitmaschine.local/`. The link is the same on the hotspot and in
client mode; `avahi-daemon`, which `./zm install` sets up, publishes the
name. If it does not work (some Android phones in client mode), use the
IP address: on the hotspot always `http://10.42.0.1/`, otherwise the one
the router hands out. The service mode shows both under „WLAN“ (the name
large, the IP address small below it), and so does the web interface
under System. The service mode also shows the QR code „Webinterface
öffnen“; it is described under „Wi-Fi and hotspot“.

**No login:** anyone on the same Wi-Fi can control everything, including
stopping the recording and shutting down. On the hotspot only the Wi-Fi
password protects it.

**Clock with battery (DS3231, optional):** with it the Pi knows the time
right after a boot, and the display shows clock times without a phone. The
first phone that opens the web interface after a boot still sets both, the
Pi's clock and the battery clock. So set it once with a phone (or the
internet) after wiring it ([README](../README.md), „Wiring the clock“),
and again when its battery was changed.

**Clock without battery:** on the hotspot there is no network time. The
first phone that opens the web interface after a boot sets the Pi's clock
to its own; until then the display shows only the day, no clock times. So
after every power cut or reboot, open the web interface
once with a phone. If the overlay shows wrong times after that (the
phone's clock was wrong), reboot the Pi and open the web interface with a
phone whose time is right: until the next reboot no other phone changes
the clock.

The pages keep themselves up to date: what another phone changes shows up
here after a few seconds. Top right says „Verbunden“ (connected); if
„Verbinde …“ pulses there, the Pi cannot be reached right now and the page
reconnects by itself.

The four pages (bar at the bottom):

- **Status:** recorder (recording, paused, error) with the last picture,
  free space and how long it will last, temperature, undervoltage warning,
  player, version. Tapping the recorder leads to „Recorder“. At the end
  is the **Anleitung** (guide): board, pin assignment of the buttons (as
  this Pi has them in `config.txt`), what the buttons do and how the
  service mode works.
- **Szenen** (scenes): at the top, the running recording at a glance:
  title, live since or „Pausiert“, pictures and interval; if the recorder
  is not recording right now, a red label says so. Tapping it leads to
  „Recorder“. If no recording is running, „Neue Aufnahme“ leads there.
  Below are the other scenes in the order of the display; tapping one
  opens it, the arrow on the right says so. To reorder, tap „Reihenfolge
  ändern“ above the list: the arrows turn into handles to drag them by,
  and „Fertig“ makes them links again. The live scene always stays first
  and cannot be moved. Hidden scenes are marked „ausgeblendet“. At the very end, shut
  until tapped and only while it holds scenes, the **Papierkorb** (trash)
  with how many scenes and how much space they take: each with
  „Wiederherstellen“ (restore) and „Endgültig löschen“ (delete for good),
  for more than one also „Papierkorb leeren“ (empty). Deleting for good
  asks first and cannot be undone; only then is the space on the SD card
  free again.
- **Edit scene** (tap a scene): title, description and „In der Wiedergabe
  zeigen“ (show in playback). The display skips a hidden scene when
  paging and in the automatic run; its pictures are kept. „Löschen“
  (delete) moves the scene into the trash at once and back to the list;
  „Rückgängig“ in the message below undoes it. A deleted scene is gone
  from the display; restored, it is back at its old place and hidden if
  it was. The live scene is edited under „Recorder“; there „Löschen“ is
  greyed out and says why: end the recording first.
- **Recorder:** at the top, large, the camera image, refreshed about once
  a second, for aiming; like „Kamera ausrichten“ in the service mode. It
  also comes without a live scene and during a pause; none of it is saved.
  Below it „Kamerabild drehen“ (see „Turning screen and camera picture“
  above). Below, the running recording: live since or „Pausiert“, pictures,
  interval, last picture, the last error, „Pausieren“ or „Fortsetzen“ and
  „Beenden“. Then the settings of the live scene: title, description,
  interval and „In der Wiedergabe zeigen“, saved with one button; a new
  interval applies after the next picture. A hidden live scene keeps
  recording. If no recording is running, the form „Neue Aufnahme“ with
  title, description and interval is shown there.
- **System:** version, host name and addresses of the Pi, „Neu starten“
  and „Herunterfahren“ (both ask first). Under-voltage now or since boot
  shows a warning at the top of the card, see „Under-voltage“ under
  Troubleshooting. A Pi that was shut down starts
  again only after it was briefly cut from power. Two rows lead to pages
  of their own: **WLAN wechseln** (see „A new Wi-Fi from the phone“),
  with the news of the last switch on the row, and **Player** (overlay,
  title card, turning the screen, the service ring). While the service
  ring is on, the Player row says so in amber, as a reminder to turn it
  off before a festival.

**Pausing:** the scene stays the live scene and stays first, but the
camera takes no pictures. Visitors see no pause on the display: after
three times the interval, `JETZT` disappears, as with a failed camera.
„Fortsetzen“ continues recording in the same scene; if the pause was
longer than two intervals, it is a marked gap.

**Stopping** („Beenden“): asks first and is the last chance to set title,
description and „In der Wiedergabe zeigen“. Afterwards no scene is live.
The stopped scene stands first on the display and in the list and can be
dragged elsewhere afterwards. A recording ends the same way when a new
live scene starts in the service mode or with `./zm scene new`; the
stopped one then stands right behind the new one.

**Service:** the web interface is the service `zeitmaschine-web.service`,
set up by `./zm install`. It runs in festival and desktop mode, as
`xstage` (not as root) and with lower priority than player and recorder.
`./zm status` shows it, `./zm logs` contains its messages. After the
player, `./zm update` also checks whether the web interface answers, and
rolls back otherwise (see „Update and rollback“). A Pi that was installed
before the web interface existed gets the service with the next
`./zm install`; until then `./zm update` reminds you.

## Update and rollback

```bash
cd ~/TimelapseRecorder
./zm update --dry-run   # only shows what would happen
./zm update
```

Or in the service mode: „Update“ → „Ja“ (see „Update from the service
mode“ below).

`./zm update` needs: no local changes in the checkout, festival mode (the
player must be running) and internet. It always goes to the newest `main`
on GitHub: it fetches `main` from `origin` by name (no upstream needs to be
set up) and puts the checkout on the branch `main` at that commit, from
whatever branch it was on. A branch pushed to the Pi stays as it is, but is
no longer what runs. It refuses if that would lose commits: a local `main`
or a detached HEAD with commits that no other branch and no remote has.
Then it builds the Python environment for the new `requirements.lock`
while the old version keeps running (nothing has changed yet if pip
fails), stops what runs of recorder, player and web interface (recording
pauses for this), puts the checkout on the new commit, switches the
environment, brings the data to the current format and starts again what
it stopped.

Then it checks for 30 s: the player must run the new commit, must have
started after the update and must keep beating (three heartbeats about
5 s apart in `~/zeitmaschine-data/player-heartbeat.json`; the first comes
after the first frame). Then the web interface must answer on
`http://127.0.0.1/api/health` within 30 s. Otherwise `zm` rolls back to
the previous commit by itself and says what was missing. It rolls back
too if it stops halfway after the checkout: a step failing, a
`systemctl stop`, a reboot or shutdown (systemd stops the update first
and waits up to 5 min for it to go back) or Ctrl-C. Only a power cut
leaves no rollback behind (see below). Only one `zm update` or
`zm rollback` runs at a time (a lock on `.git/zm.lock`); a second one
refuses.

Which GitHub repository the Pi follows is shown by `./zm status` (line
`origin`). `./zm update` fetches `main` from there. If the Pi follows a fork
(e.g. `xstageproject/TimelapseRecorder`), the fork has to be synced with
`andreaheilrath/TimelapseRecorder` on GitHub first.

Back by hand to the state before the last update:

```bash
./zm rollback
```

This resets the code to the commit before the last update, back on the
branch it was on then (or detached, as it was), and switches the Python
environment back. It needs no internet and leaves `config.txt` alone. It refuses if the checkout has moved on since the update, or after
an automatic rollback (then the old state is already there). Data format
migrations stay; the older version reads them.

If the services, polkit rule, button block or `zm` in the checkout differ
from what `./zm install` last wrote, `zm update` and `zm rollback` say so
at the end, every time until `./zm install` ran: then run it, and
`sudo reboot` afterwards if the button block changed. `zm update` and
`zm rollback` write neither services nor `config.txt`.

A power cut during an update leaves no rollback behind. The service
status then says „Update abgebrochen, der Pi startete neu“ (for an hour
after the boot); `./zm status` shows which commit runs, `./zm update`
again or `./zm rollback` sets it straight. After a reboot or shutdown
during an update the old version runs again; the line shows nothing then,
as an outcome from before the boot is not shown (the log has it:
`journalctl -u zeitmaschine-update -b -1`).

### Update from the service mode

„Update“ in the service mode runs `zm update` without a password prompt:
the player starts `zeitmaschine-update.service`, which the polkit rule
lets `xstage` start and nothing else. The unit runs as root, from root's
own copy of `zm` in `/usr/local/sbin/zeitmaschine-update`, which
`./zm install` writes; git, pip and the Python CLI still run as `xstage`.
So a new `zm` from `main` takes effect for the service mode only after the
next `./zm install`. Before the first `./zm install` with this unit the
entry says „Update fehlgeschlagen“. The unit survives a switch to the
desktop (`IgnoreOnIsolate`); while it runs, the player refuses „Pi neu
starten“, „Herunterfahren“, „Desktop“ and a second „Update“ with „Update
läuft“. After 45 min systemd stops an update that still runs (a hung
step), and it goes back.

The service status shows the progress as „Letzte Aktion: Update: …“:
„lädt den neuesten Stand“, „installiert <commit>“, „startet neu mit
<commit>“, „prüft <commit>“, then „jetzt auf <commit>“ (with „./zm install
nötig“, see above) or „schon auf dem neuesten Stand“. While the update
runs the service mode closes only 20 min after the last press, not
after 2 min, and Esc does not switch to the desktop, just like „Desktop“,
„Pi neu starten“ and „Herunterfahren“. The player restarts on
the way; the new one opens the service mode once by itself to show the
outcome (only for an update from the service mode, at most 15 min after
it ended), and the line stays for an hour.

A refusal or failure says why, in short:

| Text | Meaning |
| --- | --- |
| Update fehlgeschlagen: kein Internet (Hotspot?) | fetch failed; in hotspot mode the Pi has no internet: switch to client mode first |
| Update abgelehnt: lokale Änderungen auf dem Pi | uncommitted changes in the checkout |
| Update abgelehnt: Player läuft nicht | not in festival mode |
| Update abgelehnt: erst ./zm install | the Pi was installed before the web interface |
| Update abgelehnt: Commit nur auf dem Pi | the switch would lose commits |
| Update abgelehnt: main ohne requirements.lock | origin's `main` is broken |
| Update fehlgeschlagen (pip-Installation), nichts geändert | the new environment could not be built |
| Update fehlgeschlagen (neuer Player lief nicht), zurück auf <commit> | the health check failed, the automatic rollback worked; likewise „Webinterface antwortete nicht“, „Datenmigration“, „abgebrochen“ and others |
| Update fehlgeschlagen (…), Zurückgehen auch: ./zm logs | the rollback failed too: look at the Pi |
| Update abgebrochen, der Pi startete neu | power cut during the update, no rollback |

`zm update` writes these states to `~/zeitmaschine-data/update-status.json`
(see [data-format.md](data-format.md)); a `./zm update` by hand does too.
The whole story: `journalctl -u zeitmaschine-update`.

The Python environments are in `~/.local/share/zeitmaschine/venvs/`, the
services use `venvs/current`. Two are kept. An old `.venv` in the checkout
is no longer used and can be deleted.

### Restoring config.txt by hand

`./zm install` backs up `config.txt` before every change as
`/boot/firmware/config.txt.zm-backup-YYYYmmdd-HHMMSS`. Old `gpio-key`
lines stay, commented out with `# disabled by zm: `. The block written by
`zm` sits between
`# BEGIN zeitmaschine (written by zm, do not edit)` and
`# END zeitmaschine`. Back to the backup:

```bash
ls /boot/firmware/config.txt.zm-backup-*
sudo cp -p /boot/firmware/config.txt.zm-backup-<stamp> /boot/firmware/config.txt && sync && sudo reboot
```

After that, the block and the `# disabled by zm: ` lines are gone until
`./zm install` runs again. There is no `zm uninstall`. If `./zm install`
found an old autostart, it lies next to it as
`/etc/xdg/autostart/timelapse.desktop.disabled-by-zm`; restore it with:

```bash
sudo mv /etc/xdg/autostart/timelapse.desktop.disabled-by-zm /etc/xdg/autostart/timelapse.desktop
```

All the way back to the old installation: put the old SD card back in.

## Importing old pictures from a USB stick

The stick must be formatted **exFAT**, not FAT32: FAT32 holds only about
65,000 files per folder, which at a 30 s interval is about 22 days of
recording.

1. Old card in the Pi: press Esc, the old program quits and the desktop
   appears. In the file manager, copy the folder
   `TimelapseRecorder/projects` to the stick. Reboot.
2. New card in the Pi: open the desktop (Esc), plug in the stick, open a
   terminal:
   ```bash
   cd ~/TimelapseRecorder
   ./zm import-legacy --dry-run /media/xstage/<STICK>/projects
   ./zm import-legacy /media/xstage/<STICK>/projects
   ./zm scene list
   ```
   Each old project becomes a scene that is not live, with the folder name
   as title. The pictures are copied, the stick is only read. For each
   project the output says how many pictures were imported and how many
   were skipped, including how many had no readable timestamp. Pictures
   from before 27 Feb 2024 have a different stamp and are skipped.
3. If new pictures were added on the old card in the meantime: copy again,
   import again. Only the new ones are added.
4. Back to the Zeitmaschine (icon, |◀+▶| for 5 s, or reboot).

Without a path, `./zm import-legacy` looks in `~/TimelapseRecorder/projects`.
Keep the old card and the stick as a backup.

The old pictures only know the time since the recording started; the
clock time from the file date counts as unconfirmed. So old scenes show
only the day, `Tag 03`, without a clock time. From day 128 of a recording on,
the old stamp reads the days wrong.

## Troubleshooting

```bash
./zm status          # version, origin, mode, services, last picture, free space
./zm logs -f         # logs of player, recorder, watcher, web interface and Wi-Fi, live
./zm logs -b         # everything since the last boot
```

- **`./zm install` stops with „zm needs a fresh Raspberry Pi OS 64-bit
  Trixie“:** wrong system (Bookworm, 32-bit). Flash a new card, see
  [README](../README.md). Nothing was changed.
- **Under-voltage** („Strom: Unterspannung jetzt!“ or „… seit dem
  Start“ at the top of the service mode, in amber; on the web interface's
  System page a red warning, or for one that has passed the note „Die
  Stromversorgung war seit dem Start zeitweise zu schwach“; `power: …`
  once in `./zm logs`): the Pi's firmware
  saw its supply drop below about 4.6 V, now or at some point since boot.
  „gedrosselt“ means it also slowed the CPU down. A weak supply makes
  installs and updates crash and leaves empty or broken files. Use the
  official Raspberry Pi power supply (Pi 3: 5.1 V 2.5 A, Pi 4: 5.1 V 3 A)
  and a short, thick cable, no USB hub or phone charger, then reboot: the
  „seit dem Start“ flag clears only with a reboot. `vcgencmd
  get_throttled` shows the raw bits (`0x0` is good; `0x50005` is
  under-voltage and throttling now and since boot). „Jetzt gedrosselt“,
  a plain line without under-voltage, is most likely heat: give the Pi
  air or a heat sink. Heat that only happened since boot shows nowhere
  but on the status page's note.
- **Black screen, the log says `no display, waiting for one`:** the Pi
  sees no screen. Check the HDMI cable and that the screen is on; the
  player starts by itself within seconds once it is found.
- **Black screen, player keeps restarting:** `./zm logs -f`. An error in
  `config.toml` is shown there with section and key.
- **Buttons do not respond:** rebooted after `./zm install`? After every
  player start the log says `buttons from …`. Only ▶| does not respond:
  GPIO 27 instead of 18, see „Wiring the buttons“ in the
  [README](../README.md).
- **Desktop: buttons type into windows, |◀+▶| does not lead back:** the
  watcher is not running. If the log says `cannot read the buttons`,
  `python3-evdev` is missing; systemd then does not restart it.
  `./zm install` installs it, then reboot.
- **Update always rolls back, the player reports commit `unknown`:** the
  player cannot read `git` in the checkout, usually because the checkout
  belongs to another user. `ls -ld ~/TimelapseRecorder` must show
  `xstage`.
- **„Update fehlgeschlagen“ right after „Ja“:** the Pi has no
  `zeitmaschine-update.service` yet; run `./zm install` once. If the line
  stays at „Update gestartet“: `journalctl -u zeitmaschine-update -n 30`.
- **Recorder does not record:** `./zm status`. If it says
  `no_live_scene`: run `./zm scene new` first. Camera in the USB 2.0 port?
  Below 500 MB free space it stops (`[recorder] min_free_mb`). If it says
  `paused`: the recording is paused in the web interface, press
  „Fortsetzen“ there.
- **Web interface does not open:** `./zm status` must show
  `zeitmaschine-web.service active`, and on the Pi
  `curl -s http://127.0.0.1/api/health` must return `{"ok":true}`. Is the
  phone on the same Wi-Fi as the Pi? If the service is missing entirely:
  `./zm install`.
- **Web interface does not come back after a change to `config.toml`:**
  `./zm logs` shows „config.toml: …“. Fix the error; the service retries
  every 30 seconds and then comes back by itself.
- **Clock time missing in the overlay:** without a network the Pi does not
  know the time after a reboot; the time since the recording started still
  runs correctly.
