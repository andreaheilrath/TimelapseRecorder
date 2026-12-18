import { cn } from "cn";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { TONES } from "@/features/status/tones";
import {
  type ButtonPin,
  type SystemInfo,
  useGetSystemQuery,
} from "@/shared/api/generated";
import { PinDiagram } from "./PinDiagram";
import {
  CLOCK_WIRES,
  HEADER_NAMES,
  KIND_STYLE,
  type PinKind,
  headerPins,
  pinOf,
  textSymbol,
} from "./board";

/**
 * How the Pi is wired and how the buttons work. Reads only the button pins
 * from "/api/system", so it can move to a tab of its own. The way back,
 * below a tab, is in the header.
 */
export function GuidePage() {
  const { data, isError } = useGetSystemQuery();
  const buttons = data?.buttons ?? [];
  const pins = headerPins(buttons);
  return (
    <section className="space-y-4">
      <h2 className="font-heading text-lg">Anleitung</h2>

      <Card>
        <CardHeader>
          <CardTitle>Stiftleiste, Tasten und Uhr</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {data ? (
            <SourceNotice buttons={buttons} configTxt={data.config_txt} />
          ) : (
            <p className="text-muted-foreground">
              {isError
                ? "Belegung nicht erreichbar; die Tasten fehlen im Bild."
                : "Lade Belegung …"}
            </p>
          )}
          <PinDiagram pins={pins} />
          <Legend />
          <p>
            Pi so hinlegen, dass die Stiftleiste rechts ist und die LAN-Buchse
            zu dir zeigt.
          </p>
          <p>
            Der Bildschirm kommt an HDMI 0: von den beiden Micro-HDMI-Buchsen an
            der linken Kante die obere, direkt neben dem USB-C-Anschluss.
          </p>
          {data && <ButtonTable buttons={buttons} />}
          <Wiring />
          <ClockWiring />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Tasten im Normalbetrieb</CardTitle>
        </CardHeader>
        <CardContent>
          <Steps rows={NORMAL} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Servicemodus</CardTitle>
        </CardHeader>
        <CardContent>
          <Steps rows={SERVICE} />
        </CardContent>
      </Card>
    </section>
  );
}

/** Says when the pins shown are the defaults, not read on this device. */
function SourceNotice({
  buttons,
  configTxt,
}: {
  buttons: ButtonPin[];
  configTxt: SystemInfo["config_txt"];
}) {
  const missing = buttons.filter((b) => !b.in_config);
  if (missing.length === 0) {
    return (
      <p className="text-muted-foreground">
        Belegung aus /boot/firmware/config.txt; Änderungen dort gelten erst nach
        einem Neustart.
      </p>
    );
  }
  const text =
    configTxt === "unreadable"
      ? "Standardbelegung, /boot/firmware/config.txt auf diesem Gerät nicht lesbar."
      : missing.length === buttons.length
        ? "Standardbelegung, auf diesem Gerät nicht gefunden."
        : `Teilweise Standardbelegung: für ${missing
            .map((b) => textSymbol(b.symbol))
            .join(", ")} auf diesem Gerät nicht gefunden.`;
  return (
    <p role="status" className={cn("rounded-md p-2", TONES.warn)}>
      {text}
    </p>
  );
}

const LEGEND_ORDER: PinKind[] = [
  "button",
  "clock",
  "gnd",
  "3v3",
  "5v",
  "other",
];

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground">
      {LEGEND_ORDER.map((kind) => (
        <li key={kind} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className={cn("size-3 rounded-full", KIND_STYLE[kind].dot)}
          />
          {KIND_STYLE[kind].legend}
        </li>
      ))}
    </ul>
  );
}

function ButtonTable({ buttons }: { buttons: ButtonPin[] }) {
  const partial = buttons.some((b) => b.in_config);
  return (
    <table className="w-full text-left">
      <thead className="text-muted-foreground">
        <tr>
          <th className="py-1 font-normal">Taste</th>
          <th className="py-1 font-normal">GPIO</th>
          <th className="py-1 font-normal">Pin</th>
        </tr>
      </thead>
      <tbody>
        {buttons.map((b) => (
          <tr key={b.button} className="border-t">
            <td className="py-1.5">
              <span className="text-primary">{textSymbol(b.symbol)}</span>{" "}
              {b.name}
              {partial && !b.in_config && (
                <span className="text-muted-foreground"> (Standard)</span>
              )}
            </td>
            <td className="py-1.5 font-mono">{b.gpio}</td>
            <td className="py-1.5 font-mono">{pinOf(b.gpio) ?? "–"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Wiring() {
  return (
    <div className="space-y-2">
      <h3 className="font-heading">Verdrahtung</h3>
      <ul className="list-disc space-y-1 pl-5">
        <li>
          Jede Taste kommt zwischen ihren GPIO-Pin und einen beliebigen GND-Pin.
        </li>
        <li>
          Kein Widerstand nötig: Das gpio-key-Overlay schaltet den internen
          Pull-up ein und reagiert, wenn der Pin auf GND gezogen wird.
        </li>
        <li>
          GPIO 2 und 3 haben auf der Platine feste Pull-ups mit 1,8 kΩ; für
          Tasten ist das in Ordnung.
        </li>
        <li>Die 12-V-LEDs der Tasten werden nicht am Pi angeschlossen.</li>
      </ul>
    </div>
  );
}

/** The battery clock, which a Pi may have or not. */
function ClockWiring() {
  return (
    <div className="space-y-2">
      <h3 className="font-heading">Uhr mit Batterie (DS3231)</h3>
      <table className="w-full text-left">
        <thead className="text-muted-foreground">
          <tr>
            <th className="py-1 font-normal">Uhr</th>
            <th className="py-1 font-normal">Kabel</th>
            <th className="py-1 font-normal">Pi</th>
            <th className="py-1 font-normal">Pin</th>
          </tr>
        </thead>
        <tbody>
          {CLOCK_WIRES.map(({ pin, wire, colour, chip, text }) => (
            <tr key={pin} className="border-t">
              <td className="py-1.5">
                <span
                  className={cn(
                    "rounded-sm border border-foreground/50 px-1.5 font-semibold",
                    chip,
                    text,
                  )}
                >
                  {wire}
                </span>
              </td>
              <td className="py-1.5">{colour}</td>
              <td className="py-1.5 font-mono">{HEADER_NAMES[pin - 1]}</td>
              <td className="py-1.5 font-mono">{pin}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="list-disc space-y-1 pl-5">
        <li>Nur anstecken, wenn der Pi keinen Strom hat.</li>
        <li>VCC kommt an 3,3 V, nicht an 5 V.</li>
        <li>
          Die Uhr ist freiwillig. Mit ihr kennt der Pi die Uhrzeit auch nach dem
          Ausschalten, ohne Internet.
        </li>
        <li>
          Gestellt wird sie vom Internet oder vom ersten Handy, das nach dem
          Einschalten diese Weboberfläche öffnet.
        </li>
      </ul>
    </div>
  );
}

const NORMAL: [string, string][] = [
  ["◀◀ / ▶▶ tippen", "kurzer Sprung zurück bzw. vor"],
  [
    "◀◀ / ▶▶ halten",
    "Fahrt zurück bzw. vor, die schneller wird; beim Loslassen geht es weiter wie vorher",
  ],
  ["▶/❚❚", "Wiedergabe anhalten oder weiterlaufen lassen"],
  [
    "|◀ / ▶|",
    "vorherige bzw. nächste Szene: erst die Titelkarte, dann läuft die Szene von vorn. Nach der letzten kommt wieder die erste. Mehrmals drücken blättert durch die Titelkarten.",
  ],
];

const SERVICE: [string, string][] = [
  [
    "Öffnen",
    "|◀ und ▶| zusammen 5 s halten. Sofort erscheint ein Ring mit dem Hinweis, ihn für den Festivalbetrieb auszuschalten; wer vorher loslässt, öffnet nichts. Den Ring schaltet man unter System → Player aus, damit Besucher den Weg nicht entdecken; das Menü öffnet dann nach denselben 5 s.",
  ],
  [
    "Menü",
    "◀◀ / ▶▶ wählen, ▶/❚❚ öffnet, |◀ oder ▶| schließt den Servicemodus.",
  ],
  [
    "Einträge",
    "Kamera ausrichten · WLAN & Weboberfläche · Tastentest · Neue Live-Szene · Update · Pi neu starten · Herunterfahren · Desktop",
  ],
  [
    "WLAN",
    "„WLAN & Weboberfläche“ ist ein Untermenü: Adresse & QR-Codes · Zum Hotspot wechseln (läuft er, „Zum bekannten WLAN wechseln“) · Hotspot-WLAN-Passwort neu (nur, solange der Hotspot läuft) · Zurück. |◀ oder ▶| führt hier zurück ins Menü.",
  ],
  [
    "Dialoge",
    "„Abbrechen“ ist vorausgewählt. ◀◀ / ▶▶ wechseln, ▶/❚❚ bestätigt, |◀ oder ▶| bricht ab.",
  ],
  [
    "Ansichten",
    "Jede Taste schließt sie, zurück in das Menü, aus dem sie kamen. Der Tastentest schließt erst nach 5 s ohne Tastendruck.",
  ],
  ["Ohne Eingabe", "Nach 2 min schließt sich der Servicemodus."],
  [
    "Desktop",
    "Hin über den Eintrag „Desktop“. Zurück: |◀ und ▶| wieder 5 s halten oder das Symbol „Zeitmaschine starten“.",
  ],
];

function Steps({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="space-y-3">
      {rows.map(([term, text]) => (
        <div key={term} className="grid grid-cols-[6.5rem_1fr] gap-2">
          <dt className="text-muted-foreground">{textSymbol(term)}</dt>
          <dd className="min-w-0">{textSymbol(text)}</dd>
        </div>
      ))}
    </dl>
  );
}
