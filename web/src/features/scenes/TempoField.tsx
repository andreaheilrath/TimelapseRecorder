import { useId } from "react";
import { Button } from "@/components/ui/button";
import { FieldError } from "@/features/recording/fields";
import { formatSpan } from "./format";

/** null is the player's default (params.py). */
const CHOICES = [null, 1, 2, 3, 4, 6, 8, 10];
const DEFAULT_TEMPO = 3;
/** Pictures the display shows per second (GRUND_FPS). */
const PICTURES_PER_S = 30;

/** How fast the player shows a scene, with how long it then runs (Z1). */
export function TempoField({
  value,
  onChange,
  frameCount,
  error,
}: {
  value: number | null;
  onChange: (value: number | null) => void;
  frameCount: number;
  error?: string;
}) {
  const id = useId();
  // One set by hand in scene.toml may not be among the chips.
  const choices = CHOICES.includes(value) ? CHOICES : [...CHOICES, value];
  const runtime = frameCount / (PICTURES_PER_S * (value ?? DEFAULT_TEMPO));
  return (
    <div className="space-y-2">
      <span
        id={`${id}-label`}
        className="block text-sm leading-none font-medium"
      >
        Tempo
      </span>
      <div
        role="group"
        aria-labelledby={`${id}-label`}
        aria-describedby={
          error === undefined ? `${id}-hint` : `${id}-hint ${id}-error`
        }
        className="grid grid-cols-4 gap-2"
      >
        {choices.map((tempo) => (
          <Button
            key={tempo}
            type="button"
            variant={value === tempo ? "default" : "outline"}
            aria-pressed={value === tempo}
            className="px-1"
            onClick={() => onChange(tempo)}
          >
            {tempo === null ? "Standard" : `${tempo}×`}
          </Button>
        ))}
      </div>
      <p id={`${id}-hint`} className="text-xs text-muted-foreground">
        Standard ist {DEFAULT_TEMPO}×. Die Szene läuft damit etwa{" "}
        {formatSpan(runtime)}.
      </p>
      <FieldError id={`${id}-error`} text={error} />
    </div>
  );
}
