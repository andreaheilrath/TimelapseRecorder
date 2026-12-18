# Zeitmaschine – Interaktions-Spec

Stand: 2026-12-04 · Status: Entwurf, offene Punkte am Ende

Diese Spec beschreibt, was die Zeitmaschine tut, wenn jemand vor ihr steht.
Sie ist die Grundlage für die Implementierung und für die Tests: Jede Regel
hat eine Kennung (z. B. `Z4`), die in den Testnamen wieder auftaucht.

Wie es technisch umgesetzt wird, steht hier nicht. Ausnahme: Abschnitt 9
legt messbare Anforderungen an Performance und Robustheit fest.

## 1. Grundidee

Die Zeitmaschine ist eine interaktive Kunstinstallation für Festivals. Sie
zeigt Timelapse-Aufnahmen natürlicher Vorgänge, die normalerweise zu langsam
ablaufen, um sie wahrzunehmen, und lässt Besucher die Zeit darin anhalten,
vor- und zurückdrehen.

Sie soll sich nicht wie ein Videoplayer anfühlen, sondern wie ein Instrument,
mit dem man die Zeit bewegt.

> Die Zeitmaschine soll nicht selbst spektakulär aussehen. Sie soll sichtbar
> machen, wie spektakulär die Welt ist, wenn man ihre zeitliche Dimension
> verändert.

### Gestaltungsprinzipien

- Bedienbar ohne Erklärung.
- Jeder Druck hat sofort eine sichtbare Wirkung.
- Erkunden statt navigieren. Keine Menüs, keine Einstellungen.
- Das Bild steht im Mittelpunkt, die Oberfläche tritt zurück.
- Läuft auch ohne Publikum von selbst.
- Keine Eingabe führt zu einem Zustand, aus dem man nicht wieder herauskommt.

## 2. Begriffe

| Begriff | Bedeutung |
| --- | --- |
| Szene | Eine Timelapse-Aufnahme: eine Folge von Einzelbildern plus Metadaten (Titel, Zeitstempel). |
| Position | Wo in der Szene wir gerade sind, als Bildnummer (darf Nachkommastellen haben). |
| Grundzustand | `Play` oder `Pause`. Dahin kehrt die Wiedergabe nach jedem Spulen zurück. |
| 1× | Normale Wiedergabe: `GRUND_FPS` Bilder pro Sekunde, davon jedes `TEMPO`-te Bild der Szene. Eine Szene kann ihr eigenes `TEMPO` haben (Z1). |
| Fahrt | Bewegung durch die Zeit, ausgelöst von ◀◀ oder ▶▶. |
| Vorschau | Titelkarte vor einer Szene. |
| Besuchermodus | Jemand hat in den letzten `INAKTIV_TIMEOUT` Sekunden eine Taste gedrückt. |
| Ablaufmodus | Niemand hat gedrückt. Die Installation spielt alle Szenen in Schleife. |

## 3. Bedienelemente

Fünf beleuchtete Arcade-Buttons in einer Reihe unter dem Display, in zwei
Gruppen:

    [ ◀◀ ] [ ▶/❚❚ ] [ ▶▶ ]     [ |◀ ] [ ▶| ]
          Zeit                  Szene

| Button | Aufgabe |
| --- | --- |
| ◀◀ Zurück | Zeit rückwärts bewegen |
| ▶/❚❚ Play/Pause | Zeit anhalten oder weiterlaufen lassen |
| ▶▶ Vor | Zeit vorwärts bewegen |
| \|◀ Vorherige | Vorherige Szene |
| ▶\| Nächste | Nächste Szene |

Es gibt keine weiteren Bedienelemente für Besucher. Funktionen für das Team
vor Ort laufen über eine versteckte Tastenkombination (Abschnitt 7).

## 4. Zeitsteuerung

### Grundzustand

- **Z1** Play/Pause wechselt zwischen `Play` (1× vorwärts) und `Pause`
  (Stillstand). Die Wirkung tritt beim Drücken ein, nicht beim Loslassen.
  - 1× zeigt `GRUND_FPS` Bilder pro Sekunde und dabei nur jedes `TEMPO`-te
    Bild der Szene. So läuft sie gleichmäßig, und der Pi muss nicht mehr
    Bilder laden als bei `TEMPO` 1. Das letzte Bild wird immer gezeigt.
  - Im Webinterface kann jede Szene ein eigenes `TEMPO` bekommen (1 bis
    10). Eine Änderung gilt sofort, auch in der laufenden Szene.
- **Z2** An den Tasten gibt es keine dauerhaft einstellbaren
  Geschwindigkeiten und keine Zeitlupe. Nach jeder Fahrt gilt wieder der Grundzustand.

### Fahrt mit ◀◀ / ▶▶

Ein Druck auf ◀◀ oder ▶▶ startet sofort eine Fahrt in die jeweilige Richtung.
Es gibt keine Unterscheidung zwischen kurzem und langem Druck, auf die das
System warten müsste. Stattdessen hat jeder Druck eine Mindestwirkung, und
wer länger hält, fährt weiter und schneller.

- **Z3** Beim Drücken beginnt die Fahrt ohne Verzögerung mit `SPUL_START`.
- **Z4** Solange die Taste gehalten wird, beschleunigt die Fahrt innerhalb von
  `RAMPE` weich auf `SPUL_MAX`.
- **Z5** Ein Druck wirkt mindestens `MIN_FAHRT` lang, auch wenn die Taste
  vorher losgelassen wird (Tippen). Eine solche kurze Fahrt bremst am Ende
  über `AUSROLLEN` weich in den Grundzustand ab.
- **Z6** Wird die Taste nach mehr als `MIN_FAHRT` losgelassen, endet die Fahrt
  sofort, ohne Nachlauf. So kann man gezielt an einer Stelle anhalten.
- **Z7** Nach der Fahrt gilt der Grundzustand: bei `Play` weiter mit 1×
  vorwärts, bei `Pause` Stillstand. Das gilt auch nach einer Fahrt mit ◀◀.
- **Z8** Ein erneuter Druck in dieselbe Richtung während einer laufenden Fahrt
  setzt sie fort, ohne die Geschwindigkeit zu senken. Schnelles mehrfaches
  Tippen ergibt so eine zusammenhängende Fahrt.
- **Z9** Play/Pause während einer Fahrt ändert nur den Grundzustand, die Fahrt
  läuft weiter. Das Overlay zeigt den neuen Grundzustand sofort an.

Ergebnis in der Übersicht:

| Grundzustand | Eingabe | Ergebnis |
| --- | --- | --- |
| Play | ▶▶ tippen | kurzer, sichtbarer Sprung nach vorn, dann weiter mit 1× |
| Play | ◀◀ tippen | kurzer Sprung zurück („nochmal sehen“), dann weiter mit 1× vorwärts |
| Play | ▶▶ / ◀◀ halten | Fahrt beschleunigt; beim Loslassen sofort weiter mit 1× |
| Pause | ▶▶ / ◀◀ tippen | kurzer Sprung, danach Stillstand |
| Pause | ▶▶ / ◀◀ halten | Fahrt beschleunigt; beim Loslassen sofort Stillstand |
| beliebig | mehrmals schnell tippen | Sprünge reihen sich zu einer Fahrt aneinander |

### Beide Richtungen gleichzeitig

- **Z10** Werden ◀◀ und ▶▶ gleichzeitig gehalten, gilt die zuletzt gedrückte.
  Die Fahrt dreht sofort um und beginnt wieder mit `SPUL_START`.
- **Z11** Wird die zuletzt gedrückte losgelassen, während die andere noch
  gehalten ist, übernimmt die andere (wieder ab `SPUL_START`).

### Anfang und Ende der Szene

- **Z12** Erreicht eine Fahrt den Anfang oder das Ende, bleibt die Position
  dort stehen, solange die Fahrt andauert. Den Anschlag zeigt eine
  Leuchtkante am Bildrand (O9). Es wird nicht umgebrochen.
- **Z13** Endet eine Fahrt am Anfang und der Grundzustand ist `Play`, läuft die
  Szene von dort mit 1× vorwärts.
- **Z14** Erreicht die Wiedergabe mit 1× das Ende (oder endet eine Fahrt am
  Ende bei `Play`), bleibt das letzte Bild `ENDE_HALTEN` lang stehen. Danach:
  - im **Besuchermodus**: das Bild läuft zurück zum Anfang (Z16), von dort
    spielt dieselbe Szene mit 1× weiter, ohne Schnitt und ohne Vorschau;
  - im **Ablaufmodus**: Vorschau der nächsten Szene.
- **Z15** Bei `Pause` am Ende passiert nichts, bis jemand drückt oder
  `INAKTIV_TIMEOUT` abläuft (A3).
- **Z16** Rücklauf: Nach dem Halten am Ende (Z14, Besuchermodus) läuft das
  Bild innerhalb von `RUECKLAUF` rückwärts bis zum ersten Bild und von dort
  mit 1× vorwärts weiter (Anfahren nach Z17).
  - Der Rücklauf fährt über `ANFAHREN` weich aus dem Stillstand an und
    bremst über `ANFAHREN` weich ab, bis er auf dem ersten Bild steht.
    Dazwischen wird er weich schneller und wieder langsamer, aber nie
    langsamer als `SPUL_START` (Z2: keine Zeitlupe). Ist die Szene für
    `RUECKLAUF` zu kurz, läuft er dazwischen durchgehend mit `SPUL_START`
    und dauert entsprechend kürzer; reicht der Weg auch dafür nicht, werden
    Anfahren und Abbremsen kürzer. Eine Szene mit nur einem Bild hat keinen
    Rücklauf.
  - Währenddessen zeigt das Display nur das Bild: kein Overlay, kein Symbol,
    kein Fortschrittsbalken. Ein Overlay von vorher endet, wenn der Rücklauf
    beginnt. Der Live-Punkt folgt seiner eigenen Regel (O8).
  - Jeder Tastendruck beendet den Rücklauf an der aktuellen Stelle, nichts
    springt. Play/Pause hält dort an (`Pause`). ◀◀ oder ▶▶ starten von dort
    eine normale Fahrt (Z3); danach gilt der Grundzustand `Play` (Z7). |◀ und
    ▶| wechseln die Szene (S1). Das Overlay erscheint wie bei jedem Druck
    (O2), mit dem Symbol des neuen Zustands.
  - Beginnt währenddessen der Ablaufmodus (A3), läuft der Rücklauf zu Ende.
    Die Szene spielt danach mit 1×, und an ihrem Ende folgt die nächste.
- **Z17** Anfahren und Abbremsen: Die Wiedergabe mit 1× setzt am Anfang
  einer Szene nicht schlagartig ein und bleibt am Ende nicht schlagartig
  stehen.
  - Beginnt sie am ersten Bild (nach der Vorschau, S7 und S8; nach dem
    Rücklauf, Z16), fährt sie über `ANFAHREN` weich aus dem Stillstand auf
    1× an.
  - Läuft sie mit 1× auf das letzte Bild zu, bremst sie über `ANFAHREN`
    weich ab und kommt genau auf dem letzten Bild zum Stehen. Sie läuft nie
    darüber hinaus, und erst dort beginnt `ENDE_HALTEN` (Z14). In einer
    frischen Live-Szene gilt dasselbe vor dem neuesten Bild (L4); kommt
    dort eine neue Aufnahme dazu, läuft die Wiedergabe weich bis zu ihr
    weiter (L2).
  - Das gilt im Ablaufmodus und im Besuchermodus. In sehr kurzen Szenen
    geht das Anfahren direkt ins Abbremsen über, ohne 1× zu erreichen.
  - `ANFAHREN` ist kurz, weil unter 1× jedes Bild länger steht: Ein langes
    Anfahren sähe aus wie Ruckeln (Z2).
  - Alles andere bleibt, wie es ist: Play/Pause wirkt sofort und ohne
    Anfahren (Z1), auch nach einer Pause am ersten Bild, und Fahrten
    beginnen und enden wie bisher (Z3–Z13).

## 5. Szenen und Vorschau

- **S1** |◀ und ▶| wechseln sofort zur vorherigen bzw. nächsten Szene und
  zeigen deren Vorschau. Die Liste ist ringförmig (nach der letzten kommt die
  erste).
- **S2** Jede Szene beginnt am Anfang mit `Play` und 1×, unabhängig davon, ob
  vorher pausiert war.
- **S3** Ein Szenenwechsel bricht eine laufende Fahrt ab. Eine noch gehaltene
  Spultaste wird ignoriert, bis sie losgelassen ist.
- **S4** Mehrfaches schnelles Drücken von ▶| blättert durch die Titelkarten.
  Jede Karte erscheint sofort; die Wiedergabe startet erst `VORSCHAU_DAUER`
  nach dem letzten Druck.
- **S5** Wird eine Szenentaste gedrückt, während die andere schon gehalten
  ist, löst sie keinen Wechsel aus (siehe auch Servicemodus, E6).

### Vorschau

- **S6** Inhalt der Vorschau, über dem abgedunkelten ersten Bild der Szene:
  - Position in der Sammlung, z. B. `ZEITMASCHINE — 03 / 12`
  - Titel der Szene
  - optional eine kurze Beschreibung
  - reale Dauer im Verhältnis zur Laufzeit, z. B. `7 Tage in 45 Sekunden`
    (nur wenn Zeitstempel vorhanden sind)

  Wie lange die Titelkarte steht (`VORSCHAU_DAUER`), ist in der
  Weboberfläche einstellbar (System → Player), von 0 bis 10 s in Schritten
  von 0,5 s; wirksam ab dem nächsten Szenenwechsel, ohne Neustart. Bei 0 s
  gibt es keine Titelkarte: Jede Szene startet sofort, ohne Überblendung,
  auch im Ablaufmodus, und S4 blättert direkt durch die Szenen. Der Druck
  auf eine Szenentaste blendet dann wie jeder Tastendruck das Overlay ein
  (O2); steht der Szenentitel auf „Bei Tastendruck“ (O10), zeigt er den
  Namen der neuen Szene.

  Einen Schritt über 10 s steht „Bis Start“: Die Titelkarte bleibt, bis
  ein Besucher Play/Pause (S8), ◀◀ oder ▶▶ (S9) drückt. Szenentasten
  blättern weiter durch die Karten.
  Im Ablaufmodus steht sie `VORSCHAU_DAUER` aus der `config.toml`, und
  beginnt der Ablaufmodus (A1), während eine Karte steht, läuft die Szene
  nach dieser Dauer los.
- **S7** Nach `VORSCHAU_DAUER` blendet die Vorschau weich in die Wiedergabe
  über, die dabei anfährt (Z17).
- **S8** Play/Pause beendet die Vorschau sofort und startet die Wiedergabe
  (Anfahren nach Z17).
- **S9** ◀◀ oder ▶▶ beenden die Vorschau sofort und wirken direkt auf die
  Szene (▶▶ startet eine Fahrt ab dem Anfang, ◀◀ stößt an den Anfang an).
- **S10** Szenen ohne lesbare Bilder werden übersprungen. Gibt es gar keine
  Szene, zeigt das Display ruhig `ZEITMASCHINE` auf Schwarz und reagiert
  weiter auf Tasten, ohne abzustürzen.
- **S11** Szenen, die im Webinterface ausgeblendet sind, gehören nicht zur
  Sammlung: Sie erscheinen weder beim Blättern noch im Ablaufmodus und zählen
  in `03 / 12` nicht mit. Wird die laufende Szene ausgeblendet, zeigt das
  Display die Vorschau der Szene, die jetzt an ihrer Stelle steht. Eine
  ausgeblendete Live-Szene nimmt weiter auf.
- **S12** Im Webinterface gelöschte Szenen liegen im Papierkorb. Für das
  Display sind sie verschwunden wie eine ausgeblendete Szene (S11), auch
  wenn die laufende gelöscht wird. Wiederhergestellt steht eine Szene
  wieder an ihrem alten Platz, so weit es geht. Erst endgültig gelöscht
  sind ihre Bilder weg. Die Live-Szene lässt sich nicht löschen, solange
  die Kamera in sie aufnimmt.

## 5a. Live-Szene

Die Kamera nimmt während des Festivals auf. Die Szene, in die gerade
aufgenommen wird, ist die Live-Szene. Ihr Ende ist die Gegenwart.

- **L1** Es gibt höchstens eine Live-Szene. Sie steht immer an erster Stelle
  (`01 / 12`) und läuft nach dem Einschalten als erste.
- **L2** Neue Aufnahmen verlängern die Live-Szene während der Wiedergabe. Die
  Position springt dabei nicht, nur der Fortschrittsbalken passt sich an.
- **L3** Das neueste Bild ist `JETZT`. ▶▶ bis zum Anschlag führt dorthin
  (Z12 gilt).
- **L4** Erreicht die Wiedergabe mit `Play` das neueste Bild:
  - im **Besuchermodus** bleibt sie dort. Das Overlay zeigt `JETZT`, und jede
    neue Aufnahme erscheint, sobald sie da ist (weich angefahren, Z17);
  - im **Ablaufmodus** geht es nach `ENDE_HALTEN` zur nächsten Szene (Z14).
- **L5** Die Vorschau der Live-Szene zeigt statt der Dauer `seit 3 Tagen · live`.
- **L6** Die Live-Szene gilt nur als live, wenn das neueste Bild jünger ist als
  `LIVE_FRISCH`. Ist die Kamera ausgefallen, verhält sie sich wie eine normale
  Szene (kein `JETZT`, Ende nach Z14). Die Wiedergabe läuft davon unberührt.
- **L7** Hat die Live-Szene noch kein Bild, wird sie übersprungen (S10).

### Zeit mit und ohne Batterie-Uhr

Der Pi 4 hat selbst keine Uhr, die ohne Strom weiterläuft. Ohne Netz kennt
er nach einem Neustart die Uhrzeit nicht, außer es ist eine Batterie-Uhr
(DS3231) angesteckt. Sie ist freiwillig.

- **L8** Die Aufnahmezeit (Zeit seit Beginn der Szene) läuft nie rückwärts.
  Ist die Systemuhr nach einem Neustart nicht verlässlich, zählt der Recorder
  ab dem letzten Bild weiter und markiert die Lücke. Wird die Uhr später
  bestätigt, bevor der Pi neu startet, bekommen die Bilder seit dem Start
  des Pi ihre echte Uhrzeit nachträglich (L9).
- **L9** Eine Uhrzeit wird nur angezeigt, wenn sie für das Bild bestätigt
  ist (O6).
  - Die Uhr des Pi gilt als bestätigt, sobald der Netzwerk-Zeitabgleich sie
    bestätigt hat oder ein Handy sie gestellt hat: Das erste Handy, das nach
    dem Start des Pi das Webinterface öffnet, stellt die Uhr auf seine
    Uhrzeit. Sie bleibt bestätigt bis zum nächsten Neustart des Pi, auch
    wenn das Netz danach wegfällt; bis dahin stellt kein weiteres Handy sie
    um.
  - Eine Batterie-Uhr bestätigt die Uhr gleich nach dem Start. Das erste
    Handy stellt trotzdem beide, die Uhr des Pi und die Batterie-Uhr. Eine
    Batterie-Uhr, die vor 2026 steht (leere Batterie), zählt nicht.
  - Bilder, die vorher seit demselben Start des Pi aufgenommen wurden,
    bekommen ihre Uhrzeit nachträglich, auch über Neustarts des Recorders
    hinweg. Über einen Neustart des Pi hinweg nicht: Bilder aus einer
    Laufzeit des Pi, in der die Uhr nie bestätigt wird, zeigen für immer
    keine Uhrzeit.

### Pause und Ende einer Aufnahme

- **L10** Die Live-Szene kann im Webinterface pausiert und fortgesetzt
  werden.
  - Pausiert bleibt sie die Live-Szene und steht weiter an erster Stelle
    (L1), aber die Kamera nimmt keine Bilder auf. Das Kamerabild zum
    Ausrichten gibt es weiter.
  - Fortsetzen nimmt in derselben Szene weiter auf. Der Takt bleibt: War
    die Pause kürzer als die Zeit bis zum nächsten Bild, kommt es, wann es
    ohnehin fällig war, sodass Pausieren kein Bild vorzieht. War sie
    länger, kommt das nächste Bild gleich, ohne erst ein ganzes Intervall
    abzuwarten. Dauert die Pause länger als zwei Intervalle, ist sie eine
    Lücke wie jede andere (L8).
  - Im Player altert eine pausierte Live-Szene wie eine, deren Kamera
    ausgefallen ist (L6): Nach `LIVE_FRISCH` (Standard: 3 ×
    Aufnahmeintervall) verschwindet `JETZT`. Von der Pause selbst zeigt das Display nichts;
    Besucher müssen sie nicht kennen.
- **L11** Wann immer eine Aufnahme endet (Beenden im Webinterface oder eine
  neue Live-Szene aus dem Servicemenü oder dem Webinterface), wird die
  beendete Szene die erste normale Szene: direkt nach dem Platz der
  Live-Szene, ob vorher eine Reihenfolge festgelegt war oder nicht. Alle
  anderen Szenen behalten ihre Reihenfolge untereinander. Sie ist die
  neueste Szene, deshalb steht sie vorn; im Webinterface lässt sie sich
  danach woandershin ziehen.

## 6. Automatischer Ablauf

- **A1** Nach dem Einschalten startet die Wiedergabe ohne Bedienung, mit der
  Vorschau der ersten Szene.
- **A2** Im Ablaufmodus folgen alle Szenen in Endlosschleife (Z14).
- **A3** Nach `INAKTIV_TIMEOUT` ohne Tastendruck wechselt die Installation in
  den Ablaufmodus. Eine Pause wird aufgehoben, die aktuelle Szene läuft mit 1×
  weiter und danach geht es zur nächsten. Es wird nicht zu einer Startszene
  zurückgesprungen.
- **A4** Jeder Tastendruck startet den Besuchermodus (bzw. verlängert ihn).

## 7. Eingaben und Robustheit

- **E1** Eingaben werden nie blockiert, auch nicht während Überblendungen.
  Eine Überblendung bricht ab, wenn die Eingabe es erfordert.
- **E2** Tastenwiederholungen des Betriebssystems werden ignoriert. Zählt nur,
  wann eine Taste gedrückt und wann sie losgelassen wird. Entprellen
  übernimmt der Kernel.
- **E3** Wird eine Taste länger als `KLEMM_TIMEOUT` gehalten, gilt sie als
  losgelassen (klemmende Taste, jemand lehnt sich darauf). Sie wird ignoriert,
  bis sie wirklich losgelassen ist. Das wird geloggt.
- **E4** Tasten, die beim Start bereits gedrückt sind, werden ignoriert, bis
  sie losgelassen werden.
- **E5** Jede Kombination gleichzeitig gedrückter Tasten führt zu einem
  definierten Zustand. Zeit- und Szenentasten beeinflussen sich nur über die
  Regeln S3 und Z9.
- **E6** Servicemodus. Öffnen: |◀ und ▶| gemeinsam `SERVICE_HALTEN` lang
  halten; sofort erscheint ein Fortschrittsring mit „Servicemodus – weiter
  halten“, darunter groß der Hinweis, dass sich der Ring für den
  Festivalbetrieb in der Weboberfläche (System → Player) ausschalten lässt.
  Wer vorher loslässt, öffnet nichts. Ausgeschaltet, damit Besucher den Weg
  nicht entdecken, zeigt das Halten nichts, bis nach derselben Zeit das Menü
  öffnet. Standard: an; der Hinweis ab der ersten Sekunde soll dafür sorgen,
  dass das Ausschalten vor dem Festival nicht vergessen wird. Über dem Menü stehen
  Statuszeilen, nur was beim Einrichten oder bei einem Fehler hilft:
  Version (für das Update), freier Speicher, die Uhrzeit nur, solange sie
  unbestätigt ist, WLAN-Modus und Adresse, Recorder, Zeit seit der letzten
  Aufnahme, letzter Fehler und letzte Aktion. Szenen, Live-Szene und den
  Speicher laut Recorder zeigt die Weboberfläche, die verlorenen Frames das
  Log des Players (`./zm logs`). Meldet die Firmware des Pi
  Unterspannung, jetzt oder seit dem Start, steht davor, ganz oben und in
  Bernstein, auch in den Ansichten, „Strom: Unterspannung jetzt!“ oder
  „Strom: Unterspannung seit dem Start“, mit „gedrosselt“, wenn der Pi gerade gedrosselt ist. Ist er
  ohne Unterspannung gerade gedrosselt (meist Hitze), steht dort eine
  gewöhnliche Zeile „Jetzt gedrosselt“; Drosselung oder Hitze, die nur seit
  dem Start einmal war, zeigt der Servicemodus nicht. Darunter ein Menü: Kamera ausrichten
  · WLAN & Weboberfläche · Tastentest · Neue Live-Szene · Update · Pi neu
  starten · Herunterfahren · Desktop. ◀◀/▶▶ wählen, Play öffnet, |◀ oder
  ▶| schließt den Servicemodus. „WLAN & Weboberfläche“ öffnet ein
  Untermenü, mit dem Namen als Überschrift: Adresse & QR-Codes · Zum
  Hotspot wechseln · Hotspot-WLAN-Passwort neu · Zurück. Läuft der
  Hotspot, heißt der zweite Eintrag „Zum bekannten WLAN wechseln“, sonst
  (auch wenn der WLAN-Modus unbekannt ist) „Zum Hotspot wechseln“: Er sagt,
  was „Ja“ tut, und „wechseln“, weil das eine das andere ersetzt. Der Dialog
  erklärt es ausführlicher: was getrennt wird und was danach gilt.
  „Hotspot-WLAN-Passwort neu“ gibt es nur, solange der Hotspot läuft; sonst
  fehlt der Eintrag ganz, statt grau dazustehen. Wechselt der Modus, während
  das Untermenü offen ist, folgen die Einträge sofort; die Auswahl bleibt
  auf ihrem Eintrag, und fällt er weg, auf dem davor. Im Untermenü wählen ◀◀/▶▶ und öffnet Play wie im Menü;
  |◀ oder ▶| und „Zurück“ führen eine Ebene zurück ins Menü, auf „WLAN &
  Weboberfläche“. Aktionen (Zum Hotspot wechseln/Zum bekannten WLAN
  wechseln, Hotspot-WLAN-Passwort neu, Neue Live-Szene, Update, Pi neu
  starten, Herunterfahren, Desktop) öffnen einen Bestätigungsdialog, z. B. „Wirklich
  herunterfahren?“, mit „Abbrechen“ und „Ja“; „Abbrechen“ ist vorausgewählt,
  ◀◀/▶▶ wechseln, Play bestätigt, |◀ oder ▶| bricht ab. Ansichten schließt
  jede Taste (zurück in das Menü, aus dem sie kamen), außer im Tastentest: Kamera ausrichten zeigt
  das Kamerabild im Vollbild, etwa einmal pro Sekunde neu; darüber stehen
  nur die Zeilen des Recorders (Zustand, letzte Aufnahme, letzter Fehler).
  Diese Bilder werden nicht gespeichert, die normale Aufnahme läuft weiter.
  „Adresse & QR-Codes“ zeigt Modus, Netzname, Adresse und QR-Codes, von
  den Statuszeilen nur die zur Unterspannung (E8). Tastentest zeigt jede gedrückte Taste
  mit Namen, darüber alle Statuszeilen wie im Menü; die Ansicht schließt erst nach 5 s ohne Tastendruck. Neue
  Live-Szene startet sofort mit dem Titel „Live“ und Datum, wenn die Uhrzeit
  bestätigt ist, sonst „Live“ mit fortlaufender Nummer. Update („Wirklich auf
  den neuesten Stand updaten? Die Aufnahme pausiert kurz.“) holt den
  neuesten Stand von `main` und installiert ihn wie `./zm update`;
  Aufnahme und Wiedergabe starten dabei neu. Kommt der neue Player nicht
  hoch, geht es von selbst zurück auf den alten Stand. Fortschritt und
  Ergebnis stehen eine Stunde lang als „Letzte Aktion: Update: …“ in der
  Statuszeile, mit dem neuen Commit oder dem Grund für einen Fehlschlag
  (z. B. kein Internet im Hotspot). Solange das Update läuft, schließt der
  Servicemodus erst nach 20 min ohne Eingabe, und Pi neu starten, Herunterfahren,
  Desktop (auch Esc, E7) und ein zweites Update sagen nur „Update läuft“. Der neu
  gestartete Player öffnet den Servicemodus einmal von selbst, um das
  Ergebnis zu zeigen. Solange der
  Servicemodus offen ist, wirken die Tasten nicht auf die Wiedergabe. 2 min
  ohne Eingabe schließen ihn (während eines Updates 20 min), auch aus dem
  Untermenü; ein offener Dialog gilt dann als abgebrochen. Er öffnet immer
  im Menü.
  Mit einer USB-Tastatur (ohne Maus) geht es auch: F1 öffnet den
  Servicemodus sofort, ohne Halten; wer eine Tastatur ansteckt, ist Personal.
  ↑ und ← wirken wie ◀◀, ↓ und → wie ▶▶, Enter (auch auf dem Ziffernblock)
  wie Play; Rücktaste schließt: im Dialog „Abbrechen“, in einer Ansicht
  zurück in das Menü, aus dem sie kam, im Untermenü zurück ins Menü, im Menü den Servicemodus,
  wie |◀ oder ▶|. Pfeile, Enter
  und F1 zeigt der Tastentest nicht, nur die Rücktaste verlässt ihn. Ist der
  Servicemodus zu, tun diese Tasten nichts, außer F1. Eine Taste, die in
  `[keys]` einer Arcade-Taste zugeordnet ist (Standard a/s/d/q/e), bleibt
  diese Taste, auch auf dem Pi: im Tastentest wie in der Wiedergabe. Esc
  wechselt weiterhin zum Desktop (E7).
  Das Menü geht den Statuszeilen vor: Passt es nicht ganz darunter, fallen
  Statuszeilen weg, bis es passt: zuerst WLAN, dann freier Speicher,
  Version, „Jetzt gedrosselt“ und Uhrzeit; die Zeilen des Recorders, die
  letzte Aktion und die Zeile zur Unterspannung nicht. Reicht das nicht
  (kleiner Bildschirm), rollt das Menü mit der Auswahl, mit mindestens drei
  sichtbaren Zeilen, und ein Pfeil am Rand zeigt, dass darüber oder
  darunter Einträge verborgen sind.
  Ganz unten steht eine Legende, was die Tasten gerade tun; jede Taste ist
  als runder Knopf mit ihrem Symbol gezeichnet, wie an der Maschine. Im
  Menü: ◀◀ ▶▶ Auswahl · ▶/❚❚ Öffnen · |◀ ▶| Schließen; im Untermenü
  ebenso, nur |◀ ▶| Zurück. Im Dialog: ◀◀ ▶▶
  Wählen · ▶/❚❚ Bestätigen · |◀ ▶| Abbrechen. In Kamera ausrichten und
  Adresse & QR-Codes alle fünf Tasten: Zurück. Im Tastentest alle fünf:
  Anzeigen, dazu „5 s nichts drücken: zurück“. Menü, Dialog und Ansichten
  enden über der Legende; die QR-Codes der WLAN-Ansicht nehmen den Platz
  bis dahin, höchstens 40 % der kürzeren Seite (E8). Passt die Legende nicht in eine Zeile, bricht sie
  zwischen den Teilen um; ist ein Teil allein zu breit, fällt sein Text
  weg, die Knöpfe bleiben.
- **E7** Desktop für Wartung. Hin: Esc auf einer angeschlossenen Tastatur,
  oder der Eintrag „Desktop“ im Servicemodus (E6). Die Zeitmaschine beendet
  sich, der Desktop startet; der Recorder nimmt weiter auf. Das gilt nur bis
  zum nächsten Neustart: Der Pi bootet immer in die Zeitmaschine, dauerhaft
  wechselt nur `zm mode desktop`. Zurück: |◀ und ▶| gemeinsam
  `SERVICE_HALTEN` lang halten, das Desktop-Symbol „Zeitmaschine starten“
  oder ein Neustart. Solange der Desktop läuft, tippen die Arcade-Tasten
  nichts in Fenster. Es gibt keinen automatischen Rücksprung.
- **E8** WLAN. Zwei Modi: Hotspot (eigenes WLAN „Zeitmaschine“) oder Client
  (sucht wie gewohnt bekannte Netze). Gewechselt wird nur von Hand über
  „Zum Hotspot wechseln“/„Zum bekannten WLAN wechseln“ (Servicemodus,
  Untermenü „WLAN & Weboberfläche“); nach einem Neustart gilt der
  zuletzt gewählte Modus. Ein neues WLAN verbindet das Webinterface
  (System → „WLAN wechseln“, eine eigene Seite; die Zeile dorthin zeigt,
  was der letzte Wechsel ergab): Name und Passwort tippt das
  Handy, der Dialog sagt vorher, wie es weitergeht. Der Hotspot geht dafür
  aus; klappt die Verbindung nicht binnen 45 s (falsches Passwort, WLAN
  nicht da), ist er nach etwa einer Minute wieder an, und Webinterface und
  „Letzte Aktion“ im Servicemodus sagen warum. Klappt sie, bleibt der Pi im
  Client-Modus, auch nach einem Neustart. Das
  Hotspot-Passwort wird bei der Installation zufällig erzeugt und bleibt
  gleich; nur „Hotspot-WLAN-Passwort neu“ ändert es, ein Eintrag, den das
  Untermenü nur bei laufendem Hotspot zeigt. Sichtbar ist es nur im
  Servicemodus, als Text und als QR-Code. Die Ansicht „Adresse &
  QR-Codes“ zeigt nur das WLAN: Modus, Netzname, im Hotspot das
  Passwort, die Adresse mit der IP-Adresse darunter und die QR-Codes, so
  groß der Platz erlaubt, aber höchstens 40 % der kürzeren Bildschirmseite,
  damit man sie aus der Nähe scannt; darüber höchstens die Zeile zur Unterspannung
  (E6). Im Hotspot sind es zwei QR-Codes (Verbinden; Adresse des
  Webinterface), sonst nur der zur Adresse, sobald der Pi eine hat, auch wenn
  der Modus unbekannt ist (kein NetworkManager, wie auf dem Mac). Im Hotspot öffnet sich nach dem Verbinden das Webinterface
  von selbst (Captive Portal; das Webinterface hat eine eigene Spec). Ein
  WLAN-Wechsel unterbricht die Wiedergabe nie. Das Webinterface hat keinen
  eigenen Schutz: Wer im selben WLAN ist, im Hotspot also mit dem
  Hotspot-Passwort, kann es benutzen. Das gilt bewusst auch im Client-Modus
  (Entscheidung des Betreibers).

## 8. Display

### Normale Wiedergabe

- **O1** Das Bild füllt das Display. Keine dauerhaft sichtbaren Elemente,
  außer dem Pause-Symbol (O4), dem Live-Punkt (O8) und den Elementen, die
  auf „Immer“ stehen (O10). Kein Mauszeiger, auch wenn eine Maus
  angeschlossen ist.

### Overlay

- **O2** Jeder Tastendruck blendet ein dezentes Overlay ein. Es bleibt
  sichtbar, solange eine Fahrt läuft, und blendet `OVERLAY_NACHLAUF` nach der
  letzten Aktivität aus.
- **O3** Elemente des Overlays, jedes einstellbar (O10):
  - Symbol für den Zustand: ◀◀, ▶▶, ▶ oder ❚❚
  - dünner Fortschrittsbalken über die ganze Szene. Steht er auf „Nie“,
    rücken Symbol und Zeit an seinen Platz nach unten. Den Anschlag zeigt
    in beiden Fällen die Leuchtkante (O9), nicht der Balken.
  - reale Zeit an der aktuellen Position (O6), sofern Zeitstempel vorhanden
  - Titel der Szene, oben in der Mitte
- **O4** Bei `Pause` bleibt das Pause-Symbol des Overlays unten dauerhaft
  sichtbar, auch wenn das Overlay ausgeblendet ist. Steht das Symbol auf
  „Nie“ (O10), gibt es auch in der Pause keins.
- **O5** Das Overlay sitzt am unteren Rand, also nahe bei den Tasten, damit
  Druck und Reaktion zusammengehören.

### Einstellbare Elemente

- **O10** In der Weboberfläche (System → Player) ist für jedes Element
  einstellbar, wann es erscheint: Szenentitel, Symbol, Fortschrittsbalken,
  Tag, Stunden und Minuten, je „Immer“, „Bei Tastendruck“ oder „Nie“.
  Standard: alles bei Tastendruck, der Titel nie. Der Player übernimmt eine
  Änderung nach spätestens 2 s, ohne Neustart.
  - „Bei Tastendruck“ blendet mit dem Overlay ein und aus (O2), „Immer“
    bleibt stehen, auch ohne Druck und im Ablaufmodus. In der Vorschau
    (S6) und im Servicemodus gibt es kein Overlay.
  - Das dunkle Band hinter der unteren Zeile erscheint nur nach einem
    Druck und nur, wenn ein Element auf „Bei Tastendruck“ steht. Ohne Band
    hat jedes Element einen Schatten, damit es auf hellem Bild lesbar
    bleibt; der Titel oben hat ihn immer.
  - Die Teile der Zeit erscheinen je für sich: Steht der Tag auf „Immer“
    und die Uhrzeit auf „Bei Tastendruck“, steht in Ruhe `Tag 03` und nach
    einem Druck `Tag 03 · 14:32`. Minuten gibt es nur mit Stunden; ohne
    Minuten zeigt die Uhrzeit `14 h`. Ohne bestätigte Uhrzeit steht nur
    der Tag (O6). `JETZT` (O7) erscheint, sobald Tag oder Stunden zu sehen
    sind.
  - Der Titel steht oben in der Mitte, höchstens 70 % der Bildbreite breit
    und höchstens zwei Zeilen hoch. Er bricht zwischen Wörtern um; was
    nicht passt, endet mit „…“.

### Reale Zeit

- **O6** Statt Videolaufzeit zeigt das Overlay die Zeit innerhalb des
  aufgenommenen Vorgangs. Sie läuft beim Spulen mit.
  - Uhrzeit des Bildes bestätigt (L9): `Tag 03 · 14:32`. Der Tag zählt
    Kalendertage in der Zeitzone des Pi: `Tag 01` ist das Datum des
    Aufnahmebeginns, `Tag 02` beginnt um die nächste Mitternacht. Dahinter
    steht die Uhrzeit des Bildes. Steht der Tag auf „Nie“: `14:32`.
  - Uhrzeit nicht bestätigt: nur der Tag, `Tag 03`, egal wie Stunden und
    Minuten stehen. Das Bild bekommt das Datum von Aufnahmebeginn plus
    Aufnahmezeit (L8). Steht der Tag auf „Nie“, gibt es keine Zeit, nur den
    Fortschrittsbalken.
  - Aufnahmebeginn unbekannt: Der Tag zählt 24-h-Blöcke der Aufnahmezeit.
  - keine Zeitinformation: nur der Fortschrittsbalken
- **O7** In der Live-Szene steht am neuesten Bild `JETZT` statt der Zeit (L4).
- **O8** Ein roter Punkt blinkt wie die Aufnahmeleuchte einer Kamera
  (0,8 s an, 0,4 s aus), damit das Live-Bild auf einen Blick erkennbar ist:
  oben links, solange das neueste Bild einer frischen Live-Szene zu sehen ist
  (wie `JETZT`, auch ohne Overlay), und auf der Vorschau der Live-Szene
  hinter `· live` (L5). Im Servicemodus nicht.

### Anschlag

- **O9** Drückt eine Fahrt gegen das Ende oder den Anfang der Szene (Z12),
  leuchtet am Bildrand in Fahrtrichtung eine weiche Kante in Bernstein auf:
  rechts am Ende (▶▶), links am Anfang (◀◀). Sie läuft vom Rand nach innen
  aus, ohne harte Linie.
  - Beim Anstoßen und bei jedem weiteren Druck gegen den Anschlag leuchtet
    sie kurz (0,3 s) kräftig auf. Danach bleibt sie schwächer stehen,
    solange die Fahrt gegen den Anschlag drückt, und blendet in 0,3 s aus,
    sobald sie das nicht mehr tut.
  - Sie kommt nur von einer Fahrt, also von einer Taste: nicht beim Halten
    am Ende (Z14), nicht beim Rücklauf (Z16), nicht im Ablaufmodus ohne
    Druck. Im Servicemodus nicht.
  - In der Live-Szene ist das Ende `JETZT` (L3); dort gilt dasselbe.
  - Links und rechts gelten so, wie Besucher das Bild sehen, auch wenn das
    Display gedreht montiert ist.

### Gestaltung

- Schwarz und gebrochenes Weiß, optional ein dezenter Bernstein-Akzent.
- Monospace-Schrift für Zeitangaben, ruhige Schrift für Titel.
- Weiche Übergänge, keine VHS-Effekte, kein Bildrauschen, kein Motion Blur.
- Hoher Kontrast, lesbar aus einigen Metern Entfernung.

## 9. Performance und Robustheit (messbar)

| Kennung | Anforderung |
| --- | --- |
| P1 | Wiedergabe mit 1× läuft mit `GRUND_FPS` ohne verlorene Frames, gemessen über 10 min. |
| P2 | Bei maximaler Spulgeschwindigkeit und im Rücklauf (Z16, zwischen seinem Anfahren und Abbremsen) werden mindestens `GRUND_FPS` Bilder pro Sekunde angezeigt. |
| P3 | Vom Tastendruck bis zur sichtbaren Änderung vergehen höchstens 50 ms. |
| P4 | Die Vorschau erscheint höchstens 100 ms nach dem Druck auf eine Szenentaste. |
| P5 | Eine Aufnahme (Kamera) beeinträchtigt die Wiedergabe nicht messbar. |
| P6 | 24 h Dauerbetrieb mit zufälligen Tastendrücken ohne Absturz und ohne wachsenden Speicherverbrauch. |
| P7 | Nach Stromausfall startet die Installation von selbst wieder, ohne Bedienung und ohne kaputte Dateien. |

## 10. Parameter (Startwerte, werden im Test eingestellt)

| Parameter | Startwert | Bedeutung |
| --- | --- | --- |
| `GRUND_FPS` | 30 | Bilder pro Sekunde bei 1×. Teilt 60 Hz glatt, damit die Wiedergabe gleichmäßig wirkt. |
| `TEMPO` | 3 | 1× zeigt jedes dritte Bild der Szene, also 90 Bilder der Szene pro Sekunde; je Szene einstellbar (Z1) |
| `SPUL_START` | 2× | Geschwindigkeit sofort beim Drücken, als Vielfaches von 1× |
| `SPUL_MAX` | ganze Szene in 8 s, mindestens `SPUL_START` | Höchstgeschwindigkeit beim Halten, abhängig von der Szenenlänge |
| `RAMPE` | 1,5 s | Zeit von `SPUL_START` bis `SPUL_MAX` |
| `MIN_FAHRT` | 0,4 s | Mindestdauer einer Fahrt (Tippen). Ergibt einen Sprung von etwa 1 s Video. |
| `AUSROLLEN` | 0,15 s | Weiches Abbremsen am Ende einer kurzen Fahrt |
| `ANFAHREN` | 0,5 s | Weiches Anfahren von 1× am Anfang und Abbremsen am Ende einer Szene (Z17), auch Anfahren und Abbremsen des Rücklaufs (Z16) |
| `ENDE_HALTEN` | 2 s | Letztes Bild stehen lassen, bevor es weitergeht |
| `RUECKLAUF` | 3 s | Dauer des Rücklaufs zum Anfang (Z16); kürzer in Szenen, in denen er sonst langsamer als `SPUL_START` wäre |
| `VORSCHAU_DAUER` | 3 s | Anzeigedauer der Titelkarte; die Weboberfläche überschreibt sie (S6), 0 = keine; im Ablaufmodus auch für „Bis Start“ |
| `OVERLAY_NACHLAUF` | 2 s | Overlay nach der letzten Aktivität ausblenden |
| `INAKTIV_TIMEOUT` | 60 s | Ohne Tastendruck: zurück in den Ablaufmodus |
| `KLEMM_TIMEOUT` | 20 s | Länger gehaltene Taste gilt als losgelassen |
| `SERVICE_HALTEN` | 5 s | Haltedauer zum Öffnen des Servicemodus (E6) und zur Rückkehr vom Desktop (E7) |
| `LIVE_FRISCH` | 3 × Aufnahmeintervall | Bis zu diesem Alter des neuesten Bildes gilt die Live-Szene als live |

## 11. Offene Punkte

- **Display:** Modell, Auflösung, Bildwiederholrate, Ausrichtung (vermutlich
  hochkant). Bis zur Klärung sind Auflösung und Drehung in der Konfiguration
  einstellbar.
- **Datenmenge:** Anzahl der Szenen, Bilder pro Szene, RAM des Pi. Bestimmt die
  Größe des Bild-Caches; einstellbar.
- **Button-LEDs:** Sind sie angeschlossen und gibt es 12 V in der Box? Mögliche
  Nutzung: Play pulsiert im Ablaufmodus als Einladung, gehaltene Tasten
  leuchten. Nicht Teil der ersten Umsetzung.
- **GPIO-Belegung:** „Nächste Szene“ hängt an GPIO 18 (geklärt). Offen: Sind
  Esc (GPIO 22) und Reboot (GPIO 10) von außen erreichbar?
- **Geschwindigkeitsanzeige:** Zeigt das Overlay beim Spulen nur das Symbol
  oder auch einen Faktor? Entscheidung im Test mit echten Leuten.
- **Hinweis „gedrückt halten“:** Nach drei Tipps hintereinander auf dieselbe
  Spultaste dezent einblenden? Nur wenn Tests zeigen, dass Leute das Halten
  sonst nicht entdecken.
- **Metadaten alter Projekte:** Die vorhandenen Aufnahmen kennen nur die Zeit
  seit Programmstart (in Pixeln kodiert). Die Migration übernimmt sie als
  Aufnahmezeit und das Dateidatum als unbestätigte Uhrzeit. Alte Szenen zeigen
  deshalb nur den Tag, `Tag 03`, ohne Uhrzeit. Bestätigt jemand den
  Aufnahmebeginn von Hand, zählt der Tag ab dessen Datum.
