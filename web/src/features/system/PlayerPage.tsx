import { Minus, Play, Plus } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { failureText } from "@/features/recording/errors";
import {
  useResetPlayerMutation,
  useSetPlayerMutation,
} from "@/shared/api/enhanced";
import {
  type Overlay,
  type Player,
  type Visibility,
  useGetPlayerQuery,
} from "@/shared/api/generated";
import { RotationChoice } from "@/shared/RotationChoice";
import {
  type Element,
  PREVIEW_MAX_S,
  PREVIEW_STEP_S,
  withChoice,
} from "./overlay";

const ELEMENTS: [Element, string][] = [
  ["title", "Szenentitel"],
  ["symbol", "Play-/Pause-Symbol"],
  ["progress_bar", "Fortschrittsbalken"],
  ["day", "Tag"],
  ["hours", "Stunden"],
  ["minutes", "Minuten"],
];

const CHOICES: [Visibility, string][] = [
  ["always", "Immer"],
  ["on_press", "Bei Tastendruck"],
  ["never", "Nie"],
];

/** A title long enough to show how the player wraps it. */
const SAMPLE_TITLE = "Kirschblüte im Hof";

/**
 * What the player shows: how long the title card before a scene (S6),
 * each overlay element always, after a press or never (O10), with both
 * states drawn above the choices, and whether the hold that opens the
 * service mode shows its ring (E6). A page below System, reached from its
 * row there.
 */
export function PlayerPage() {
  const { data, isError } = useGetPlayerQuery();
  const [setPlayer] = useSetPlayerMutation();
  const [resetPlayer] = useResetPlayerMutation();
  const [hint, setHint] = useState("");

  async function save(action: () => { unwrap(): Promise<unknown> }) {
    try {
      await action().unwrap();
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  function store(player: Player) {
    void save(() => setPlayer({ player }));
  }

  function choose(element: Element, value: Visibility) {
    if (!data) return;
    const { overlay, note } = withChoice(data.overlay, element, value);
    setHint(note);
    store({ ...data, overlay });
  }

  return (
    <section className="space-y-4">
      <h2 className="font-heading text-lg">Player</h2>
      <Card>
        <CardContent className="space-y-4">
          {data ? (
            <>
              <div className="space-y-1.5">
                <RotationChoice
                  legend="Bild auf dem Bildschirm drehen"
                  value={data.rotation}
                  onChoose={(rotation) => store({ ...data, rotation })}
                />
                <p className="text-xs text-muted-foreground">
                  Für einen hochkant oder kopfüber eingebauten Bildschirm. Der
                  Player dreht das Bild nach wenigen Sekunden; wähle, bis es
                  aufrecht steht. Zurücksetzen lässt die Drehung, wie sie ist.
                </p>
              </div>
              <div className="border-t border-foreground/10 pt-4">
                <TitleCard
                  seconds={data.preview_s}
                  onChange={(preview_s) => store({ ...data, preview_s })}
                />
              </div>
              <h3 className="border-t border-foreground/10 pt-4 text-sm font-medium">
                Über dem Bild
              </h3>
              <div className="grid grid-cols-2 gap-3">
                <Preview overlay={data.overlay} pressed={false} />
                <Preview overlay={data.overlay} pressed />
              </div>
              <div className="space-y-3">
                {ELEMENTS.map(([element, label]) => (
                  <Choice
                    key={element}
                    element={element}
                    label={label}
                    value={data.overlay[element]}
                    onChoose={(value) => choose(element, value)}
                  />
                ))}
              </div>
              <p
                aria-live="polite"
                className="min-h-5 text-xs text-muted-foreground"
              >
                {hint}
              </p>
              <ServiceRing
                shown={data.service_ring}
                onChange={(service_ring) => store({ ...data, service_ring })}
              />
              <Button
                variant="outline"
                className="w-full"
                onClick={() => {
                  setHint("");
                  void save(() => resetPlayer());
                }}
              >
                Auf Standard zurücksetzen
              </Button>
            </>
          ) : (
            <p className="py-4 text-muted-foreground">
              {isError
                ? "Player-Einstellungen nicht erreichbar."
                : "Lade Player-Einstellungen …"}
            </p>
          )}
        </CardContent>
      </Card>
    </section>
  );
}

/**
 * S6: seconds of the title card in steps, 0 for none; one step past the
 * longest holds it until a press (null).
 */
function TitleCard({
  seconds,
  onChange,
}: {
  seconds: number | null;
  onChange: (seconds: number | null) => void;
}) {
  const held = seconds === null;
  const shown = held
    ? "Bis Start"
    : seconds === 0
      ? "Aus"
      : `${seconds.toLocaleString("de-DE", { maximumFractionDigits: 1 })} s`;
  const step = (by: number) => {
    if (held) return onChange(by < 0 ? PREVIEW_MAX_S : null);
    const next = Math.round((seconds + by) * 10) / 10;
    onChange(next > PREVIEW_MAX_S ? null : Math.max(0, next));
  };
  return (
    <div>
      <span id="title-card-label" className="text-sm">
        Titelkarte vor jeder Szene
      </span>
      <div
        role="group"
        aria-labelledby="title-card-label"
        className="mt-1.5 grid grid-cols-[auto_1fr_auto] items-center gap-2"
      >
        <Button
          variant="outline"
          size="icon"
          aria-label="Kürzer"
          disabled={seconds === 0}
          onClick={() => step(-PREVIEW_STEP_S)}
        >
          <Minus />
        </Button>
        <span aria-live="polite" className="text-center font-mono text-sm">
          {shown}
        </span>
        <Button
          variant="outline"
          size="icon"
          aria-label="Länger"
          disabled={held}
          onClick={() => step(PREVIEW_STEP_S)}
        >
          <Plus />
        </Button>
      </div>
      <p className="mt-1.5 text-xs text-muted-foreground">
        {held
          ? "Die Titelkarte bleibt, bis jemand Play, Vor oder Zurück drückt. Ohne Besucher läuft die Szene nach kurzer Zeit los."
          : seconds === 0
            ? "Die Szene startet sofort, ohne Titelkarte."
            : "Titel und Beschreibung, bevor die Szene startet."}
      </p>
    </div>
  );
}

/** E6: the ring while both scene buttons are held, or nothing. */
function ServiceRing({
  shown,
  onChange,
}: {
  shown: boolean;
  onChange: (shown: boolean) => void;
}) {
  const switchId = useId();
  return (
    <div className="border-t border-foreground/10 pt-4">
      {/* The whole row toggles: a 44 px target for the small switch. */}
      <Label
        htmlFor={switchId}
        className="flex min-h-11 items-center justify-between gap-4"
      >
        <span>
          Ring beim Öffnen des Service-Modus zeigen
          <span className="mt-0.5 block text-xs font-normal text-muted-foreground">
            Für Festivals ausschalten, damit Besucher den Weg nicht entdecken.
            Der Service-Modus öffnet dann ohne Anzeige, nach derselben
            Haltezeit.
          </span>
        </span>
        <Switch id={switchId} checked={shown} onCheckedChange={onChange} />
      </Label>
    </div>
  );
}

function Choice({
  element,
  label,
  value,
  onChoose,
}: {
  element: Element;
  label: string;
  value: Visibility;
  onChoose: (value: Visibility) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1.5 text-sm">{label}</legend>
      <div className="grid grid-cols-3 overflow-hidden rounded-lg ring-1 ring-foreground/15">
        {CHOICES.map(([choice, text]) => (
          <label
            key={choice}
            className="relative border-foreground/15 not-first:border-l"
          >
            <input
              type="radio"
              name={`overlay-${element}`}
              value={choice}
              checked={value === choice}
              onChange={() => onChoose(choice)}
              className="peer sr-only"
            />
            <span className="flex min-h-11 cursor-pointer items-center justify-center px-1 text-center text-[0.8rem] leading-tight text-muted-foreground transition-colors peer-checked:bg-primary/15 peer-checked:font-medium peer-checked:text-foreground peer-focus-visible:ring-3 peer-focus-visible:ring-ring/50 peer-focus-visible:ring-inset">
              {text}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function shows(value: Visibility, pressed: boolean): boolean {
  return value === "always" || (pressed && value === "on_press");
}

/**
 * The player's screen without or after a press, on a plain surface:
 * title at the top, symbol, time and bar at the bottom.
 */
function Preview({ overlay, pressed }: { overlay: Overlay; pressed: boolean }) {
  const on = (element: Element) => shows(overlay[element], pressed);
  const band =
    pressed && Object.values(overlay).some((value) => value === "on_press");
  const time = [
    on("day") && "Tag 03",
    on("hours") && (on("minutes") ? "14:32" : "14 h"),
  ].filter(Boolean);
  const shadow = band ? "" : "drop-shadow-[0_1px_1px_rgb(0_0_0/0.8)]";
  const caption = pressed ? "Nach Tastendruck" : "Ohne Tastendruck";
  return (
    <figure className="space-y-1">
      <div
        role="img"
        aria-label={`Vorschau ${caption.toLowerCase()}`}
        className="relative aspect-video overflow-hidden rounded-md bg-neutral-600 text-[0.6rem] text-neutral-100"
      >
        {on("title") && (
          <p
            className={`absolute inset-x-[15%] top-[6%] line-clamp-2 text-center font-heading leading-tight ${shadow}`}
          >
            {SAMPLE_TITLE}
          </p>
        )}
        {band && (
          <div className="absolute inset-x-0 bottom-0 h-[30%] bg-black/55" />
        )}
        {on("symbol") && (
          <Play
            aria-hidden
            className={`absolute bottom-[13%] left-[6%] size-2.5 fill-current ${shadow}`}
          />
        )}
        {time.length > 0 && (
          <p className={`absolute right-[6%] bottom-[11%] font-mono ${shadow}`}>
            {time.join(" · ")}
          </p>
        )}
        {on("progress_bar") && (
          <div className="absolute inset-x-0 bottom-[5%] h-0.5 bg-neutral-100/30">
            <div className="h-full w-[62%] bg-neutral-100" />
          </div>
        )}
      </div>
      <figcaption className="text-center text-xs text-muted-foreground">
        {caption}
      </figcaption>
    </figure>
  );
}
