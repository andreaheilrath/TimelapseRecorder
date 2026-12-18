# Erster Lauf auf dem Pi – Checkliste

Was nur auf dem echten Pi geprüft werden kann. Jeder Punkt bekommt ein
Ergebnis (`ok`, `Fehler: …` oder die Messwerte). Befehle laufen als
`xstage` in `~/TimelapseRecorder`, wenn nicht anders gesagt. Anleitung zu
allem: [README](../README.md) und [operations.md](operations.md).

## 0. Kartenwechsel

- [ ] Alte SD-Karte am Mac sichern (Image) und danach nicht mehr
      beschreiben. Sie ist der Rückweg und die Quelle der alten Projekte.
- [ ] Auf der alten Karte nachsehen und notieren (per SSH oder Terminal):
  - [ ] `git -C ~/TimelapseRecorder remote -v`: Welches Repository
        verfolgt der Pi (`andreaheilrath/TimelapseRecorder` oder der Fork
        `xstageproject/TimelapseRecorder`)? Ergebnis: _offen_
  - [ ] `cat /etc/xdg/autostart/timelapse.desktop`: alter Autostart
        vorhanden? Ergebnis: _offen_
  - [ ] `grep -n gpio-key /boot/firmware/config.txt`: alte Tastenzeilen.
        Ergebnis: _offen_
- [ ] Alte Projekte auf einen exFAT-Stick kopieren ([operations.md](operations.md), „Importing old
      pictures from a USB stick“).
- [ ] Neue Karte flashen: Raspberry Pi OS 64-bit Trixie (Desktop), Benutzer
      `xstage`, Hostname, SSH, WLAN, Zeitzone `Europe/Berlin`.
- [ ] `git clone`, `./zm install --dry-run`, `./zm install`, `sudo reboot`.
- [ ] `./zm status`: `origin` ist das Repository, das der Pi verfolgen soll.
      Ist es ein Fork: vor jedem `./zm update` auf GitHub synchronisieren.

## A. Am Pi 3 prüfbar

### Installation

- [ ] `./zm install` auf der frischen Karte: Preflight-Zeile `preflight ok`,
      keine Warnung außer erwarteten. Zweiter Lauf ändert nichts.
- [ ] Auf einer Bookworm- oder 32-bit-Karte (falls zur Hand): eine Zeile,
      nichts geändert.
- [ ] `mv -T` und `sha256sum` (coreutils) sind da: `zm` braucht sie für die
      venvs. `ls -l ~/.local/share/zeitmaschine/venvs/` zeigt eine venv und
      `current` als Link darauf.
- [ ] Editable Install in der venv: `~/.local/share/zeitmaschine/venvs/current/bin/python -c "import zeitmaschine; print(zeitmaschine.__file__)"`
      zeigt auf `~/TimelapseRecorder/src/…`.
- [ ] Die Wheels kommen aus der venv, nicht von Debian:
      `…/venvs/current/bin/python -c "import pygame; print(pygame.IS_CE)"`
      gibt `True`.
- [ ] Der KMSDRM-Treiber steckt im SDL des pygame-ce-Wheels (Player
      gestoppt, auf dem Pi):
      `SDL_VIDEODRIVER=kmsdrm ~/.local/share/zeitmaschine/venvs/current/bin/python -c "import pygame; pygame.display.init()"`
      ohne Fehler.
- [ ] Gruppen: `id xstage` enthält `video`, `render`, `input`.
- [ ] `config.txt`: Backup `/boot/firmware/config.txt.zm-backup-…` da,
      Block zwischen `# BEGIN zeitmaschine …` und `# END zeitmaschine`, keine
      Windows-Zeilenenden (`file /boot/firmware/config.txt` sagt nicht
      „CRLF“).
- [ ] Alter Autostart (falls vorhanden) heißt jetzt
      `timelapse.desktop.disabled-by-zm`.
- [ ] Watchdog: `systemctl show -p RuntimeWatchdogUSec` zeigt 15 s,
      `/dev/watchdog0` existiert. 15 s ist etwa das Maximum des
      bcm2835_wdt.

### Start in die Zeitmaschine (KMSDRM)

- [ ] Nach dem Neustart erscheint der Player im Vollbild, ohne Desktop,
      ohne Konsolentext, ohne blinkenden Cursor.
- [ ] Getippt auf einer USB-Tastatur landet nichts im Login von tty1.
- [ ] Kein Mauszeiger, auch mit angeschlossener Maus.
- [ ] `./zm logs` zeigt `buttons from …`.
- [ ] Der Player kann `git` als `xstage` lesen: `commit` in
      `~/zeitmaschine-data/player-heartbeat.json` ist ein Hash, nicht
      `unknown`. (Sonst rollt jedes Update zurück.)

### Tasten

- [ ] Jede Taste per Draht von GPIO an GND auslösen (Pi 3) bzw. echte
      Tasten (Pi 4). `sudo evtest` zeigt für das gpio-key-Gerät die Codes
      30, 31, 32, 16, 18.
- [x] **GPIO 18 oder 27 für ▶|?** Ergebnis: GPIO 18, so steht es in `zm`.
      Nach dem Update auf dem Pi: `./zm install`, `sudo reboot`.
- [ ] **GPIO 22 (altes Esc) und GPIO 10 (alter Reboot):** Hängt dort eine
      Taste, die von außen erreichbar ist? Ergebnis: _offen_. `zm` belegt
      beide nicht mehr.

### Desktop und zurück (E7)

- [ ] Esc auf einer USB-Tastatur → Desktop. Recorder läuft weiter
      (`./zm status`).
- [ ] Servicemodus (|◀+▶| 5 s), „Desktop“, „Ja“ → Desktop.
- [ ] USB-Tastatur ohne Maus: F1 öffnet den Servicemodus; ↑/↓ wählen,
      Enter öffnet, Rücktaste schließt; „Desktop“, →, Enter → Desktop.
      Bei geschlossenem Servicemodus tun Pfeile, Enter und Rücktaste nichts.
- [ ] Auf dem Desktop: |◀+▶| 5 s → Zeitmaschine.
- [ ] Auf dem Desktop: Symbol „Zeitmaschine starten“ → Zeitmaschine. Fragt
      pcmanfm, ob er dem Starter vertrauen soll? Ergebnis: _offen_
- [ ] Auf dem Desktop: Neustart → Zeitmaschine.
- [ ] Auf dem Desktop tippen die Arcade-Tasten nichts (Texteditor offen).
- [ ] Kein Mauszeiger in der Zeitmaschine nach dem Rückweg.
- [ ] `systemctl isolate` in beide Richtungen ohne Passwortabfrage
      (polkit-Regel für den Player und den Watcher, die ohne Sitzung
      laufen); eine SSH-Verbindung überlebt den Wechsel.
- [ ] Der Desktop kommt über lightdm als Display-Manager.
- [ ] `./zm mode desktop`, Neustart → Desktop; `./zm mode festival`,
      Neustart → Zeitmaschine.
- [ ] Watcher ohne `python3-evdev`: Exit-Status 3, kein Neustart, im Journal
      `cannot read the buttons`. `systemctl show -p NRestarts zeitmaschine-watcher`
      bleibt stehen.

### Servicemodus und Herunterfahren

- [ ] Beim Halten erscheint sofort der Ring „Servicemodus – weiter halten“,
      darunter groß der Hinweis „Für den Festivalbetrieb (orange) den Ring
      ausschalten: Weboberfläche → System → Player“; wer vor 5 s loslässt,
      öffnet nichts.
- [ ] Ring aus (System → Player, „Ring beim Öffnen des Service-Modus
      zeigen“ aus): Innerhalb von 2 s zeigt das Halten von |◀+▶| nichts,
      kein Ring, kein Abdunkeln; nach 5 s öffnet das Menü wie sonst. Für
      Festivals so lassen, wenn Besucher zusehen können; wieder an für
      neue Betreuer.
- [ ] Solange der Ring an ist, zeigt die Zeile „Player“ auf der
      System-Seite orange „Servicemodus-Ring an: für den Festivalbetrieb
      ausschalten.“; ist er aus, steht dort nichts davon.
- [ ] Servicemodus zeigt über dem Menü Version, freien Speicher,
      WLAN-Modus und Adresse, Recorder, letzte Aufnahme (dazu letzter
      Fehler und letzte Aktion, wenn es sie gibt); die Uhrzeit nur, solange
      sie unbestätigt ist (ohne Netz nach dem Start). Alle Zeilen passen
      auf den Bildschirm.
- [ ] Menü: ◀◀/▶▶ wählen, ▶/❚❚ öffnet, |◀ oder ▶| schließt; 2 min ohne
      Eingabe schließen.
- [ ] Stromzeile: `vcgencmd get_throttled` am Pi ablesen. Bei `0x0`
      (offizielles Netzteil) zeigt der Servicemodus keine Zeile „Strom:“;
      am schwachen Netzteil (`0x50005` oder `0x50000`) steht sie ganz oben
      in Bernstein, auch in der WLAN-Ansicht, und die Systemseite im
      Webinterface warnt rot mit „Strom: Unterspannung jetzt!“ (bei
      `0x50000` leiser: „Die Stromversorgung war seit dem Start zeitweise
      zu schwach“) und dem Rat zum Netzteil; die Seite folgt binnen 10 s.
      `./zm logs` zeigt einmal `power: …`, nicht bei jedem Lesen. Nur
      Hitze seit dem Start (`0x80000`): keine Zeile, keine Warnung.
- [ ] Kamera ausrichten: Bild etwa einmal pro Sekunde neu, darüber nur
      die Recorder-Zeilen (und „Strom:“, wenn es sie gibt); die Aufnahme
      läuft weiter (`frames.csv` wächst im Takt); nach dem Schließen
      endet die Vorschau binnen 10 s (`preview_active` in
      `recorder-status.json`). Recorder gestoppt → nach 5 s Hinweis und
      Bernstein-Rahmen.
- [ ] Tastentest zeigt jede Taste mit Namen und schließt nach 5 s Ruhe.
- [ ] „WLAN & Weboberfläche“ öffnet das Untermenü mit Überschrift: im
      Client-Modus Adresse & QR-Codes · Zum Hotspot wechseln · Zurück, im
      Hotspot dazu „Hotspot-WLAN-Passwort neu“. Im Untermenü sagt die
      Legende bei |◀ ▶| „Zurück“; |◀, ▶| und „Zurück“ führen ins Menü, auf
      „WLAN & Weboberfläche“. Aus „Adresse & QR-Codes“ führt jede Taste ins Untermenü.
- [ ] Neue Live-Szene: startet sofort; Titel „Live“ mit Datum bei
      bestätigter Uhr, sonst „Live N“.
- [ ] „Update“ → „Ja“ im Client-Modus mit Internet, ohne Passwortabfrage:
      „Letzte Aktion: Update: lädt …“, dann „installiert <commit>“; der
      Servicemodus bleibt offen. Die Wiedergabe startet neu und öffnet den
      Servicemodus einmal von selbst: „Update: jetzt auf <commit>“ (oder
      „schon auf dem neuesten Stand“); `git -C ~/TimelapseRecorder status
      -sb` zeigt `main`. Im Hotspot: „Update fehlgeschlagen: kein Internet
      (Hotspot?)“, nichts wurde angehalten. Mit einer geänderten Datei im
      Checkout: „Update abgelehnt: lokale Änderungen auf dem Pi“.
- [ ] Während das Update läuft: „Desktop“ und „Pi neu starten“ sagen
      „Update läuft …“ und tun nichts.
- [ ] `sudo systemctl stop zeitmaschine-update` während „startet neu
      mit …“: zurück auf den alten Commit und Zweig, „Update
      fehlgeschlagen (abgebrochen), zurück auf <commit>“.
- [ ] „Herunterfahren“ → „Ja“ fährt herunter, auch bei offener
      SSH-Verbindung (polkit ohne Sitzung). Kein Inhibitor blockiert
      (`systemd-inhibit --list` vorher ansehen).
- [ ] „Pi neu starten“ → „Ja“ startet neu, ohne Passwortabfrage.

### WLAN und Hotspot (E8)

- [ ] Nach `./zm install`: `./zm wlan status` zeigt `client now (…),
      client at boot`. `nmcli connection show` listet „Zeitmaschine“.
      `sudo ls -l /etc/NetworkManager/system-connections/` zeigt
      `zeitmaschine-hotspot.nmconnection` als `-rw------- root root`,
      `ls -l /etc/zeitmaschine/wlan-password` `-rw-r----- root xstage`.
- [ ] `dpkg -s dnsmasq-base` zeigt `installed` (der Hotspot braucht es).
- [ ] `dnsmasq --version` zeigt 2.86 oder neuer (die DNS-Regel für AAAA
      setzt das voraus). Ergebnis: _offen_
- [ ] Deutsche SSH-Sitzung: `LANG=de_DE.UTF-8 nmcli radio wifi` zeigt
      `aktiviert` (übersetzt), `LC_ALL=C nmcli -t radio wifi` `enabled`.
      `LANG=de_DE.UTF-8 ./zm install` (oder per SSH vom Mac mit deutschem
      Locale) läuft durch. Ergebnis: _offen_
- [ ] Zweites `./zm install` behält Passwort und Modus
      (`md5sum /etc/zeitmaschine/wlan-password` vorher und nachher).
- [ ] Hotspot an (Servicemodus „WLAN & Weboberfläche“ → „Zum Hotspot wechseln“ → „Ja“): Das WLAN
      „Zeitmaschine“ erscheint auf dem Handy; die Aktion meldet
      „erledigt“ ohne Passwortabfrage. Dauer bis dahin: _offen_
- [ ] Die Wiedergabe läuft beim Umschalten in beide Richtungen ohne
      Ruckeln weiter (bei 1× zusehen); `systemctl show -p NRestarts
      zeitmaschine-player` bleibt gleich.
- [ ] Servicemodus „WLAN & Weboberfläche“ → „Adresse & QR-Codes“: nur Modus, Netzname, Passwort,
      Adresse und zwei QR-Codes, keine Statuszeilen (außer „Strom:“, wenn
      es sie gibt). Handykamera auf
      „WLAN verbinden“ → Handy im Hotspot (iPhone: _offen_, Android:
      _offen_).
- [ ] DNS-Wildcard: Laptop im Hotspot, `nslookup example.com` und
      `nslookup zeitmaschine.test` antworten mit `10.42.0.1`, ebenso
      `nslookup <Rechnername>.local 10.42.0.1` (für Android-Handys, die
      `.local` per DNS statt mDNS fragen).
      `nslookup -type=AAAA example.com 10.42.0.1` antwortet ohne
      Wartezeit mit einer leeren Antwort (NoData, nicht REFUSED oder
      SERVFAIL). Ergebnis: _offen_
- [ ] Dasselbe mit Ethernet eingesteckt (dnsmasq hat dann Upstream-Server,
      `cat /run/NetworkManager/resolv.conf`): `nslookup example.com
      10.42.0.1` gibt weiter `10.42.0.1`, `nslookup -type=AAAA example.com
      10.42.0.1` weiter eine leere Antwort (NoData), keine echte
      IPv6-Adresse von außen. Ergebnis: _offen_
- [ ] Kein Anmeldefenster (erst mit installiertem Webinterface): Nach
      dem Beitreten öffnet sich nichts von selbst, das Handy zeigt das
      WLAN als verbunden (iPhone: _offen_, Android: _offen_).
- [ ] SSH über den Hotspot: `ssh xstage@10.42.0.1` vom Laptop im Hotspot.
- [ ] `./zm wlan hotspot` per SSH über das Heim-WLAN: SSH bricht ab, der
      Hotspot kommt trotzdem.
- [ ] Zurück (Servicemodus oder `./zm wlan client`): Der Pi ist wieder im
      Heim-WLAN (`ping zeitmaschine.local`). Dauer: _offen_
- [ ] Neustart im Hotspot-Modus → Hotspot wieder da, auch mit dem
      Heim-WLAN in Reichweite. Neustart im Client-Modus → Heim-WLAN, kein
      Hotspot.
- [ ] „Hotspot-WLAN-Passwort neu“ im Hotspot: Das verbundene Handy fliegt raus und
      kommt mit dem alten Passwort nicht mehr rein, mit dem neuen QR-Code
      schon. Im Client-Modus bleibt das Heim-WLAN verbunden.
- [ ] polkit: als `xstage` ohne sudo startet
      `systemctl start zeitmaschine-wlan@client.service` ohne Passwort;
      `systemctl start zeitmaschine-wlan@setup.service` wird abgelehnt,
      ebenso `systemd-run --unit=zeitmaschine-wlan@client.service true`
      („already loaded or has a fragment file“).
- [ ] WLAN aus: `sudo nmcli radio wifi off`, dann `./zm install` bricht in
      einer Zeile ab und nennt raspi-config und `nmcli radio wifi on`;
      nichts geändert. Danach `sudo nmcli radio wifi on`.
- [ ] Hotspot an mit WLAN aus (`sudo nmcli radio wifi off`, oder ohne
      WLAN-Land): „Zum Hotspot wechseln“ → „fehlgeschlagen“; `./zm logs -n 30`
      sagt warum; `./zm wlan status` zeigt `client at boot`. Nach
      `sudo nmcli radio wifi on` ist der Pi wieder im Heim-WLAN, und nach
      einem Neustart gleich im Heim-WLAN, ohne Hotspot-Versuch
      (`./zm wlan status`: `client now (…), client at boot`). Dauer der
      fehlgeschlagenen Aktion: _offen_
- [ ] Langsamer Hotspot (der Timeout-Fall): im Client-Modus
      `time sudo systemctl start zeitmaschine-wlan@hotspot.service`, in
      einer zweiten SSH-Sitzung sofort danach
      `sudo kill -STOP $(pidof NetworkManager)`, nach 30 s
      `sudo kill -CONT $(pidof NetworkManager)`. Der Start scheitert nach
      höchstens 25 s (nmcli wartet 15 s, dann bricht systemd ab);
      `sudo grep autoconnect= /etc/NetworkManager/system-connections/zeitmaschine-hotspot.nmconnection`
      zeigt `autoconnect=false`, `./zm wlan status` `client at boot` (der
      Hotspot darf nach dem CONT noch hochkommen: `hotspot now` ist dann
      richtig), und ein Neustart landet im Heim-WLAN. Dauer: _offen_
- [ ] Das Passwort steht in keinem Log (und nicht auf einer
      Kommandozeile):
      `sudo journalctl -b | sudo grep -cFf /etc/zeitmaschine/wlan-password`
      gibt `0`.
- [ ] Hotspot von selbst beim Start (nach `./zm install`):
      `systemctl is-enabled zeitmaschine-wlan-boot` zeigt `enabled`;
      `systemctl start zeitmaschine-wlan-boot.service` als `xstage` ohne
      sudo wird abgelehnt (nicht für den Player).
- [ ] Start zu Hause im Client-Modus → Heim-WLAN, kein Hotspot.
      `./zm wlan status` zeigt `client now (<Heim-WLAN>, …), client at
      boot`; `journalctl -b -u zeitmaschine-wlan-boot` endet mit
      `client mode: joined a known network`. Der Player wartet nicht auf
      die Unit: in `systemd-analyze critical-chain zeitmaschine.target`
      hat sie höchstens Millisekunden.
- [ ] Start mit ausgeschaltetem Heim-WLAN (Router aus oder Pi woanders):
      Hotspot „Zeitmaschine“ nach rund 20 s ab NetworkManager. Zeit
      messen: `journalctl -b -u NetworkManager -u zeitmaschine-wlan-boot
      -o short-monotonic` (erste NetworkManager-Zeile bis `hotspot on for
      this boot`). Ergebnis: _offen_. `cat /run/zeitmaschine/wlan-auto`
      zeigt `no-network`; `./zm wlan status` `hotspot now (Zeitmaschine,
      10.42.0.1; automatic: no known Wi-Fi found), client at boot`;
      Servicemodus „WLAN & Weboberfläche“ → „Adresse & QR-Codes“ und Systemseite im Webinterface zeigen „Hotspot
      (automatisch, kein bekanntes WLAN gefunden)“.
- [ ] Falsches Heim-WLAN-Passwort (am Router ändern, oder das gespeicherte
      Profil: `sudo nmcli connection modify <Heim-WLAN> wifi-sec.psk
      falsch123`, danach zurück): Neustart → Hotspot nach rund 60 s ab
      NetworkManager, `cat /run/zeitmaschine/wlan-auto` zeigt
      `not-connected`, die Anzeigen „Hotspot (automatisch, WLAN nicht
      erreichbar)“ bzw. `automatic: known Wi-Fi not joined`. Ergebnis:
      _offen_
- [ ] Nach dem automatischen Hotspot wieder zu Hause (Router an, Passwort
      richtig): Neustart → Heim-WLAN von selbst, kein Hotspot, keine Datei
      `/run/zeitmaschine/wlan-auto`, `./zm wlan status` wie vorher
      `client now (…), client at boot`.
- [ ] Im automatischen Hotspot „Zum bekannten WLAN wechseln“ (oder `./zm wlan
      client`): Heim-WLAN, falls in Reichweite; `/run/zeitmaschine/wlan-auto`
      ist weg. `./zm wlan hotspot` stattdessen: `hotspot now (…), hotspot
      at boot` ohne „automatic“.
- [ ] Heim-WLAN fällt im laufenden Betrieb aus (Router aus, 2 min
      warten): kein Hotspot, der Pi bleibt im Client-Modus.
- [ ] Neustart im Hotspot-Modus mit ausgeschaltetem Heim-WLAN: Hotspot wie
      immer, `journalctl -b -u zeitmaschine-wlan-boot` sagt `hotspot mode
      at boot`, keine Datei `/run/zeitmaschine/wlan-auto`.
- [ ] Was `nmcli -t -f GENERAL.CON-UUID,IP4.ADDRESS device show wlan0` im
      Hotspot, im Client-Modus und ohne Netz (Router aus) ausgibt, notieren;
      ohne Verbindung: leeres Feld oder `--`? Ergebnis: _offen_
- [ ] `time nmcli -t -f GENERAL.CON-UUID,IP4.ADDRESS device show wlan0`
      auf dem Pi 3 (der Player bricht nach 2 s ab). Ergebnis: _offen_

### Neues WLAN über das Webinterface (E8)

Erst nach `./zm install` (neue Unit `zeitmaschine-wlan-join`, polkit-Regel,
`RuntimeDirectory` des Webdiensts). Ein Test-WLAN, das der Pi noch nicht
kennt, z. B. der persönliche Hotspot eines zweiten Handys.

- [ ] Scan im Hotspot: Pi im Hotspot-Modus,
      `nmcli -t -f SIGNAL,SECURITY,SSID device wifi list --rescan no` als
      `xstage`. Leer, alt oder aktuell? Ergebnis: _offen_. Die Liste auf
      der System-Seite zeigt dasselbe; der Name lässt sich immer tippen.
- [ ] Falsches Passwort: Handy im Hotspot, System → „WLAN wechseln“,
      Test-WLAN mit falschem Passwort → Dialog → „Jetzt wechseln“. Die
      Seite zeigt „Wechsel … gestartet“, dann ist der Hotspot weg und nach
      etwa einer Minute wieder da (Dauer: _offen_). Handy wieder in den
      Hotspot: Die Seite sagt „… hat nicht geklappt. Das Passwort stimmt
      wohl nicht. Der Hotspot ist wieder an.“, der Servicemodus „Letzte
      Aktion: WLAN „…“: Passwort falsch, Hotspot wieder an“.
      `cat /run/zeitmaschine/wlan-join` zeigt `failed`,
      `wrong-password`; `sudo ls /etc/NetworkManager/system-connections/`
      zeigt kein `zeitmaschine-join-*`; `./zm wlan status`
      `hotspot now (…), hotspot at boot` (vorher von Hand im Hotspot).
      Im automatischen Hotspot beim Start dagegen bleibt es bei
      `client at boot` und „automatisch“. Welchen Grund nennt nmcli
      wirklich (`./zm logs -n 30`, Zeile `nmcli: …`)? Ergebnis: _offen_
- [ ] WLAN nicht da: ein erfundener Name → derselbe Ablauf, Grund „Das
      WLAN war nicht zu finden.“ (oder „In 45 Sekunden …“). Ergebnis:
      _offen_
- [ ] Richtiges Passwort: Der Pi ist im Test-WLAN, das Handy dort öffnet
      `http://<Rechnername>.local/`; die System-Seite zeigt „Im WLAN „…“
      verbunden.“, `./zm wlan status` `client now (<Test-WLAN>, …), client
      at boot`. Dauer vom Tippen bis verbunden: _offen_
- [ ] Neustart danach: wieder im Test-WLAN, kein Hotspot.
- [ ] Dasselbe WLAN noch einmal (neues Passwort am Handy-Hotspot): danach
      gibt es genau ein `zeitmaschine-join-*`-Profil dafür.
- [ ] Name und Passwort mit Leerzeichen am Rand, Umlaut im Namen und
      Backslash im Passwort (am zweiten Handy so einstellen): verbindet.
- [ ] Das Passwort steht nirgends: `sudo journalctl -b | grep -c
      '<Passwort>'` gibt `0`; `ls -l /run/zeitmaschine-web/` ist leer
      oder nur `xstage` lesbar; `/run/zeitmaschine/wlan-join` nennt es
      nicht.
- [ ] polkit: als `xstage` ohne sudo startet `systemctl start
      zeitmaschine-wlan-join.service` ohne Passwortabfrage (ohne Anfrage
      endet es mit „no request from the web interface“, nichts ändert sich).

### Update und Rollback

- [ ] `./zm update --dry-run` ändert nichts.
- [ ] `./zm update` auf einen neuen Commit: Health-Check mit echten
      Herzschlägen besteht. `systemctl show -p NRestarts zeitmaschine-player`
      vorher und nachher notieren.
- [ ] `./zm update` auf einen Commit, dessen Player nicht startet (Test-
      Branch): automatischer Rollback, Meldung nennt den Grund.
- [ ] `./zm rollback` nach erfolgreichem Update: alter Commit, alte venv,
      ohne Netz. Lehnt danach ein zweites Mal ab.
- [ ] Neue venv bei geändertem `requirements.lock`: editable install drin;
      höchstens zwei venvs bleiben.
- [ ] Alle gepinnten Pakete haben Wheels für cp313/aarch64 (`./zm install`
      baut nichts aus Quellen).
- [ ] `./zm update` prüft auch das Webinterface: Ausgabe „the player and
      the web service run“.
- [ ] `./zm update` auf einen Commit, dessen Webinterface nicht antwortet
      (Test-Branch, z. B. `raise SystemExit(1)` am Anfang von `_web` in
      `__main__.py`): automatischer Rollback nach etwa 30 s, die Meldung
      nennt `GET http://127.0.0.1/api/health`; der Player-Check davor hat
      bestanden. Danach antwortet das alte Webinterface wieder.
- [ ] `./zm rollback` startet das Webinterface neu (`./zm status`).

### Webinterface als Dienst

- [ ] Nach dem Neustart im Festivalmodus und nach `./zm mode desktop` plus
      Neustart im Desktopmodus: `./zm status` zeigt in der Zeile von
      `zeitmaschine-web.service` „active“, ohne Anmeldung am Desktop.
- [ ] `curl -s http://127.0.0.1/api/health` gibt `{"ok":true}`; vom Laptop
      im selben WLAN öffnet `http://<Pi-Adresse>/` die Seite.
- [ ] Läuft als `xstage` mit Nice 10, nicht als root: PID aus
      `systemctl show -p MainPID --value zeitmaschine-web`, dann
      `ps -o user,ni,rss,cmd -p <pid>`. `systemctl show -p CPUWeight,IOWeight,MemoryMax zeitmaschine-web`
      zeigt 20, 20, 209715200.
- [ ] MemoryMax greift nur mit dem memory-Controller:
      `cat /sys/fs/cgroup/cgroup.controllers` enthält `memory`. Ergebnis:
      _offen_ (fehlt er, wirkt `MemoryMax=200M` nicht; dann
      `cgroup_enable=memory` in `/boot/firmware/cmdline.txt` erwägen)
- [ ] IOWeight greift nur mit dem bfq-Scheduler:
      `cat /sys/block/mmcblk0/queue/scheduler` zeigt `[bfq]`. Ergebnis:
      _offen_ (sonst wirkt `IOWeight=20` nicht; sicher wirkt nur `Nice=10`)
- [ ] Speicher gegen `MemoryMax=200M`: nach ein paar Minuten mit offener
      Statusseite und Szenenliste (Vorschaubilder) RSS aus `ps` und
      `systemctl show -p MemoryCurrent,MemoryPeak zeitmaschine-web`
      notieren. Am Mac (arm64 macOS) waren es 84 MiB mit pygame; der
      Dienst lädt pygame nicht mehr, das spart etwa 12 MiB. Pi 3: _offen_,
      Pi 4: _offen_
- [ ] Tippfehler in `config.toml` (etwa `port = 0` unter `[web]`): Das
      Webinterface ist weg, `./zm logs` zeigt „config.toml: web.port …“.
      Fehler beheben, ohne den Dienst anzufassen: spätestens nach 30 s
      ist es wieder da.
- [ ] Spannungswarnung aus dem Dienst heraus (Gruppe `video` für
      `/dev/vcio`): `curl -s http://127.0.0.1/api/status` enthält
      `"throttled":{`, nicht `"throttled":null`.
- [ ] Darf die Uhr stellen (L9): Nach dem `./zm update`, das
      `CAP_SYS_TIME` bringt, verlangt es `./zm install`; danach zeigt
      `systemctl show zeitmaschine-web -p AmbientCapabilities`
      `cap_net_bind_service cap_sys_time`.
- [ ] Ein Pi, der vor dem Webinterface installiert wurde: `./zm update`
      warnt „no zeitmaschine-web.service yet“; `./zm install` richtet es
      nur ein (enable), dann `sudo reboot`, `./zm status`: der Dienst
      läuft. Ein zweites `./zm install` ändert nichts.

### Webinterface am Handy

Mit einem iPhone (Safari) und einem Android-Handy (Chrome). Was die Seiten
tun: [operations.md](operations.md), „Web interface“. Ohne Kamera am Pi 3 nimmt der Recorder
nichts auf; was Bilder braucht, steht in Teil B.

- [ ] Client-Modus: Handy im selben WLAN wie der Pi, `http://<Pi-Adresse>/`
      (Adresse aus Servicemodus „WLAN & Weboberfläche“ → „Adresse & QR-Codes“ oder System-Seite) öffnet die
      Statusseite, oben rechts „Verbunden“. iPhone: _offen_, Android:
      _offen_
- [ ] Client-Modus, Servicemodus „WLAN & Weboberfläche“ → „Adresse & QR-Codes“: ein QR-Code „Webinterface
      öffnen“, darüber `Adresse: http://<Rechnername>.local/` und klein
      `oder http://<IP>/`. Handykamera auf den QR-Code öffnet die
      Statusseite. iPhone: _offen_, Android: _offen_. Ein Android, das
      `.local` nicht auflöst, kommt über die kleine IP-Adresse hin
      (welches Gerät, welche Android-Version: _offen_)
- [ ] Hotspot: Handy per QR-Code „WLAN verbinden“ in den Hotspot, dann
      QR-Code „Webinterface öffnen“ oder `http://10.42.0.1/`: Statusseite.
      iPhone: _offen_, Android: _offen_
- [ ] Ein Link für beide Modi: `http://<Rechnername>.local/` (Name aus
      Servicemodus „WLAN & Weboberfläche“ → „Adresse & QR-Codes“, Zeile „Adresse“, oder System-Seite) öffnet die
      Statusseite, im Hotspot und im Client-Modus. Vorher auf dem Pi
      `systemctl is-active avahi-daemon` (active); im Hotspot antwortet
      `ping -c1 <Rechnername>.local` vom Mac mit 10.42.0.1 (mDNS).
      Hotspot: iPhone _offen_, Android _offen_. Client-Modus: iPhone
      _offen_, Android _offen_. Klappt der Name nicht, geht die kleine
      IP-Adresse darunter (welches Handy, welcher Modus: _offen_). Heißen
      zwei Rechner im selben WLAN gleich, nennt avahi den zweiten
      `<Rechnername>-2.local`; Anzeige und Link stimmen dann nicht.
- [ ] Kein Anmeldefenster im Hotspot: Nach dem Beitreten erscheint weder
      ein Anmeldefenster (iPhone) noch die Benachrichtigung „Im Netzwerk
      anmelden“ (Android). iPhone: _offen_, Android: _offen_. Was Android
      stattdessen zeigt („Eingeschränkte Verbindung“?): _offen_
- [ ] Android mit eingeschalteten mobilen Daten bleibt im Hotspot: Chrome
      öffnet `http://<Rechnername>.local/` und `http://10.42.0.1/`, auch
      nach einigen Minuten noch. Ergebnis: _offen_
- [ ] QR-Code „Webinterface öffnen“ öffnet die Statusseite in Safari
      (iPhone) bzw. Chrome (Android), nicht in einem Mini-Browser, und sie
      lässt sich bedienen (Tab wechseln, Szene öffnen). Sonst ist nichts
      erreichbar: `http://example.com` landet auf `http://10.42.0.1/`,
      `https://example.com` lädt nicht. iPhone: _offen_, Android: _offen_
- [ ] Live-Aktualisierung: das eine Handy auf „Recorder“, das andere auf
      „Szenen“. Auf dem ersten Aufnahme starten, pausieren, fortsetzen,
      beenden; das andere zeigt jeden Schritt nach höchstens etwa 3 s, ohne
      Neuladen. Ebenso eine Titeländerung, ein neues Intervall und ein
      Umsortieren. Dauer: _offen_
- [ ] Verbindung weg und zurück: Handy kurz aus dem WLAN (Flugmodus) und
      wieder rein, oder den Dienst neu starten
      (`sudo systemctl restart zeitmaschine-web`): oben „Verbinde …“, danach
      von selbst wieder „Verbunden“ mit aktuellen Daten.
- [ ] Aufnahme starten: unter „Recorder“ das Formular „Neue Aufnahme“ mit
      Titel, Beschreibung und Intervall. Die Seite zeigt die Szene live,
      ebenso die Karte oben unter „Szenen“; `./zm status` den Recorder
      mit dieser Szene, das Display die Live-Szene an erster Stelle (mit
      Kamera, sonst übersprungen, L7).
- [ ] Pausieren: Recorder-Seite und Karte unter „Szenen“ zeigen
      „Pausiert“, die Statusseite auch, `./zm status` `recorder: paused`.
      „Fortsetzen“ macht es rückgängig.
- [ ] Live-Szene bearbeiten unter „Recorder“: Titel und ein anderes
      Intervall wählen, „Speichern“. Meldung „Gespeichert. Intervall jetzt
      …“, `./zm status` zeigt das neue Intervall. Ein Tipp auf die Karte
      unter „Szenen“ und `/szenen/<Live-Szene>` führen zu „Recorder“; der
      alte Link `/kamera` ebenso.
- [ ] Beenden: Das Blatt zeigt Titel und Beschreibung der Szene und „In
      der Wiedergabe zeigen“ an, „Abbrechen“ ändert nichts. „Beenden und
      speichern“: keine Aufnahme mehr, die Recorder-Seite zeigt wieder
      „Neue Aufnahme“, die Karte unter „Szenen“ „Keine Aufnahme läuft“,
      `./zm status` `no_live_scene`. Ohne Kamera hat die Szene keine
      Bilder: Meldung „… ist ohne Bilder beendet.“, sie erscheint in
      keiner Liste. Mit Bildern: Teil B.
- [ ] Szene bearbeiten (eine Szene mit Bildern, z. B. aus dem Import):
      Titel, Beschreibung, „In der Wiedergabe zeigen“ ändern und speichern; das
      Display übernimmt es nach ein paar Sekunden, eine ausgeblendete Szene
      kommt beim Blättern nicht mehr vor.
- [ ] Papierkorb: eine Szene mit Bildern öffnen, „Löschen“. Die Liste
      ohne sie, unten „Papierkorb · 1 Szene · … MB“; „Rückgängig“ in der
      Meldung holt sie an ihren alten Platz zurück. Noch einmal löschen,
      während das Display genau diese Szene spielt: Es wechselt binnen
      ein paar Sekunden zur Vorschau der nächsten Szene, ohne Absturz
      (`journalctl -u zeitmaschine-player` ohne Traceback). Im Papierkorb
      „Wiederherstellen“: wieder in der Liste und auf dem Display, eine
      ausgeblendete bleibt ausgeblendet. Ergebnis: _offen_
- [ ] Endgültig löschen: Der Dialog nennt Bilder und Größe und sagt, dass
      es sich nicht rückgängig machen lässt; „Abbrechen“ ändert nichts.
      Nach „Endgültig löschen“ ist `~/zeitmaschine-data/scenes/.papierkorb/`
      ohne den Ordner, und „Frei“ auf der Statusseite steigt um etwa die
      genannte Größe. Bei einer großen Szene (einige Tausend Bilder): Dauer
      bis zur Meldung: _offen_
- [ ] Live-Szene: unter „Recorder“ ist „Löschen“ ausgegraut, der Text
      darunter sagt, warum. Nach „Beenden“ lässt sie sich unter „Szenen“
      löschen; die nächste Aufnahme läuft ungestört weiter, `./zm status`
      ohne Schreibfehler.
- [ ] Formulare mit der Bildschirmtastatur am iPhone („Neue Aufnahme“ und
      die Live-Szene unter „Recorder“, „Aufnahme beenden“, „Szene
      bearbeiten“): Beim Tippen in ein Feld
      zoomt Safari nicht hinein. Mit offener Tastatur bleiben das Feld
      „Beschreibung“ und die Knöpfe unten erreichbar (scrollen genügt),
      nichts liegt unter der Tastatur fest. Dasselbe auf Android: _offen_
- [ ] Umsortieren per Finger: „Reihenfolge ändern“ antippen, aus den
      Pfeilen werden Griffe. Szene am Griff rechts ziehen, loslassen. Die
      Liste bleibt so, das Display zeigt die neue Reihenfolge. Wischen
      außerhalb des Griffs scrollt die Liste und zieht nichts. Die
      Live-Szene oben lässt sich nicht verschieben. „Fertig“: wieder
      Pfeile, ein Tipp öffnet die Szene. iPhone: _offen_,
      Android: _offen_
- [ ] Anleitung (Status → Anleitung): Die Pins in der Tabelle stimmen mit
      den Tasten überein, die dieser Pi tatsächlich nutzt (`./zm install`,
      Block in `/boot/firmware/config.txt`); ▶| zeigt den Pin, an dem die
      Taste wirklich hängt (siehe „GPIO 18 oder 27“). Ergebnis: _offen_
- [ ] Bildschirm drehen (System → Player, „Bild auf dem Bildschirm
      drehen“): 90°, 180°, 270° und zurück auf 0°. Das Display dreht binnen
      etwa 2 s, ohne Neustart und ohne Flackern oder schwarzes Bild; Titel,
      Overlay und Servicemodus stehen danach gedreht, die Schrift passt in
      die neue Breite. „Auf Standard zurücksetzen“ lässt die Drehung,
      wie sie ist. `sudo systemctl restart zeitmaschine-player`: Der Player
      startet gleich gedreht. Ergebnis: _offen_
- [ ] System → „Neu starten“ → „Jetzt neu starten“: Das Handy meldet
      „Neustart gesendet“, dann „Verbinde …“; nach dem Neustart ohne
      Zutun wieder „Verbunden“ (im Hotspot erst, wenn das Handy wieder im
      Hotspot ist). Dauer: _offen_
- [ ] System → „Herunterfahren“ → „Jetzt herunterfahren“: Das Handy meldet
      „Herunterfahren gesendet“, dann „Verbinde …“ ohne Ende; der Pi ist
      aus (grüne LED aus), das Display dunkel. Einschalten nur durch kurzes
      Trennen vom Strom.

### Stromausfall (P7)

- [ ] Stecker ziehen während der Aufnahme, wieder einstecken: Pi startet
      ohne Bedienung in die Zeitmaschine, Recorder nimmt weiter auf, die
      Lücke ist markiert, keine kaputten Dateien.
- [ ] Stecker ziehen direkt nach `./zm install` (vor dem Neustart):
      `config.txt` ist alt oder neu, nicht halb.

### Import vom USB-Stick

- [ ] exFAT-Stick wird auf dem Desktop unter `/media/xstage/<STICK>`
      eingehängt.
- [ ] `./zm import-legacy --dry-run /media/xstage/<STICK>/projects`, dann
      ohne `--dry-run`. Ausgabe je Projekt notieren (Bilder, übersprungen,
      ohne lesbaren Stempel). Ergebnis: _offen_
- [ ] Zweiter Lauf ändert nichts.
- [ ] Projekte, die länger als 127 Tage liefen? Dann lesen die Tage
      danach falsch. Ergebnis: _offen_

## B. Erst am Pi 4

### RAM und Cache

- [ ] `./zm bench` druckt eine Zeile `RAM … MB, cache_mb …: … decoded frames
      of … MB fit`. Auf Pi 3 und Pi 4 notieren:
  - Pi 3: _offen_
  - Pi 4: _offen_
- [ ] Reicht `cache_mb` (Standard 512)? Warnt `./zm install`, weil
      `cache_mb` mehr als ein Viertel des RAM ist? Entscheidung: _offen_

### Bench P1/P2

- [ ] Festivalmodus: `./zm bench` per SSH (stoppt den Player, misst auf dem
      Display, startet ihn wieder). P1 (10 min 1×, keine verlorenen Frames)
      und P2 (mindestens `GRUND_FPS` Bilder/s bei `SPUL_MAX` und im
      Rücklauf, Zeile `P2 rewind`), Exit-Code 0.
- [ ] Desktopmodus: `./zm bench` in einem Terminal auf dem Desktop.
- [ ] Schlägt P1 oder P2 fehl: Ladezeit der Bilder im Log des Players
      (`./zm logs`, Zeile „last 60 s: … decodes, p50 … ms“) mit der reinen
      Dekodierzeit vergleichen. Am Mac hält `Renderer.present()` beim Warten
      auf den Bildschirmtakt den GIL (pygame-ce 2.5.8), die Ladezeit steigt
      dadurch im Fenster von etwa 4 ms auf 60–75 ms. Ist sie auf dem Pi
      ähnlich hoch, liegt es daran und nicht am Dekodieren. Ergebnis:
      _offen_
- [ ] Beide Ergebnisse in die Tabelle in [operations.md](operations.md) („Why the Zeitmaschine
      runs without a desktop“) eintragen.

### Latenz P3/P4 (von Hand)

Mit der Handykamera in Zeitlupe (240 fps) Taste und Display zusammen
filmen, Frames zwischen Druck und sichtbarer Änderung zählen.

- [ ] P3: Tastendruck bis sichtbare Änderung ≤ 50 ms. Ergebnis: _offen_
- [ ] P4: Szenentaste bis Vorschau ≤ 100 ms. Ergebnis: _offen_

### Kamera und Recorder (P5)

- [ ] Kamera im USB-2.0-Port, `v4l2-ctl --list-formats-ext` zeigt MJPG
      1920×1080. Kein Log `camera format …, not MJPG`.
- [ ] `./zm scene new "Test" --interval 2`, Recorder nimmt auf.
- [ ] Bench während der Aufnahme: P1/P2 wie ohne Aufnahme. Ergebnis: _offen_
- [ ] Recorder läuft mit Nice 10 und IO best-effort 7: PID aus
      `systemctl show -p MainPID zeitmaschine-recorder`, dann
      `ps -o ni -p <pid>` und `ionice -p <pid>`.

### Webinterface mit Kamera

Am Handy wie in Teil A, „Webinterface am Handy“, jetzt mit Kamera.

- [ ] Recorder-Seite: Das Bild kommt nach wenigen Sekunden und erneuert
      sich etwa einmal pro Sekunde, auch ohne Live-Szene und in einer
      Pause. Kamera abziehen: Hinweis „Kamerafehler …“ über dem Bild, der
      letzte Fehler unter der Aufnahme, auf der Karte unter „Szenen“ nur
      das rote Schild; Recorder gestoppt
      (`sudo systemctl stop zeitmaschine-recorder`): „Der Recorder läuft
      nicht …“. Danach Recorder wieder starten.
- [ ] Kamerabild drehen (Recorder-Seite, unter dem Bild): Die vier
      Kacheln zeigen das Kamerabild so gedreht, wie die Wahl es dreht. Die
      aufrechte wählen: Kamerabild, Vorschaubilder unter „Szenen“ und das
      Display (laufende Szene, „Kamera ausrichten“ im Servicemodus) stehen
      binnen weniger Sekunden gleich aufrecht; die neuen Bilder der Szene
      (`~/zeitmaschine-data/scenes/<slug>/`) bleiben, wie die Kamera sie
      liefert. Ergebnis: _offen_
- [ ] Nach dem Verlassen der Recorder-Seite endet die Vorschau binnen 10 s
      (`preview_active` in `~/zeitmaschine-data/recorder-status.json`), die
      Aufnahme läuft im Takt weiter.
- [ ] Pause (L10, Intervall z. B. 10 s): „Pausieren“, dann kommen keine
      Bilder mehr (`frames.csv` der Szene wächst nicht, die Statusseite
      zählt das Alter der letzten Aufnahme hoch). Am Display bleibt die
      Szene vorn; nach etwa 3 Intervallen verschwindet `JETZT` wie bei
      einer ausgefallenen Kamera (L6), sonst zeigt das Display keine Pause.
      „Fortsetzen“: Bilder kommen wieder in derselben Szene, `JETZT` ist
      zurück; eine Pause über zwei Intervalle ist als Lücke markiert.
- [ ] Beenden mit Bildern (L11): Titel ändern, „Beenden und speichern“.
      Die Meldung sagt „… ist jetzt Szene 1.“ mit „Öffnen“; die Szene
      steht in der Liste ganz oben und am Display als erste Szene, die
      übrigen in ihrer alten Reihenfolge. Danach lässt sie sich woandershin
      ziehen. Dasselbe mit „In der Wiedergabe zeigen“ aus: Meldung „… ist
      gespeichert und ausgeblendet.“, am Display nicht zu finden.
- [ ] Neue Live-Szene im Servicemodus, während im Webinterface eine
      Aufnahme läuft: Die Karte am Handy wechselt binnen weniger Sekunden
      zur neuen Szene, die alte steht als erste Szene darunter (L11).

### Uhrzeit vom Handy (L9)

Im Hotspot, ohne Internet. Bis zum Handy öffnet niemand das
Webinterface, auch nicht der Laptop: Jeder Browser darauf stellt die Uhr.
Befehle per SSH vom Laptop im Hotspot.

- [ ] `sudo reboot`, dann einige Minuten aufnehmen (Live-Szene). Vorher:
      `timedatectl show -p NTPSynchronized` zeigt `no`, die Bilder am
      Display zeigen nur den Tag (`Tag 01`).
- [ ] Handy in den Hotspot, Webinterface öffnen. Danach:
  - [ ] `date` auf dem Pi stimmt bis auf wenige Sekunden mit dem Handy
        überein.
  - [ ] `cat ~/zeitmaschine-data/clock-confirmed.json` hat die Boot-ID
        aus `cat /proc/sys/kernel/random/boot_id` und `"source": "phone"`.
  - [ ] `cat ~/zeitmaschine-data/scenes/<slug>/clock.csv` hat eine Zeile
        `confirmed` mit dieser Boot-ID.
  - [ ] Das Display zeigt auch für die Bilder von vor dem Handy die
        Uhrzeit (`Tag 01 · 14:32`).
- [ ] Zwei Recorder-Läufe in einem Start: `sudo reboot`, aufnehmen,
      `sudo systemctl restart zeitmaschine-recorder`, weiter aufnehmen,
      erst dann das Webinterface am Handy öffnen. `clock.csv` hat zwei
      Zeilen `run` und eine `confirmed` dieser Boot-ID; das Display zeigt
      die Uhrzeit für die Bilder beider Läufe.

### Batterie-Uhr DS3231 (L9)

Verdrahtung: [README](../README.md), „Wiring the clock“. Danach
`./zm install` und `sudo reboot`.

- [ ] `cat /sys/class/rtc/rtc0/name` nennt die DS3231 (`rtc-ds1307 …`).
- [ ] `ls -l /dev/rtc0`: Die Uhr gehört dem Benutzer der Zeitmaschine.
- [ ] Im Hotspot, ohne Internet, das Webinterface am Handy öffnen.
      `date` und `cat /sys/class/rtc/rtc0/time` (UTC) stimmen mit dem
      Handy überein; `journalctl -u zeitmaschine-web` meldet `battery
      clock set from the phone`.
- [ ] Strom einige Minuten weg, im Hotspot starten, kein Handy: `date`
      stimmt, `cat /sys/class/rtc/rtc0/hctosys` zeigt `1`,
      `clock-confirmed.json` hat `"source": "rtc"`, das Display zeigt
      Uhrzeiten.
- [ ] Alle fünf Tasten gehen noch.
- [ ] Ohne angesteckte Uhr startet alles wie vorher.

### 24 h Dauerlauf (P6)

- [ ] 24 h mit zufälligen Tastendrücken und laufendem Recorder (ein
      Werkzeug für die Tastendrücke am Pi gibt es noch nicht: offen). Kein
      Absturz (`systemctl show -p NRestarts zeitmaschine-player` bleibt
      0), Speicher wächst nicht (`ps -o rss -p <pid>` am Anfang und am
      Ende). Ergebnis: _offen_
