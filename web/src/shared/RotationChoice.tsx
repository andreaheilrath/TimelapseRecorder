import { useId } from "react";
import { ROTATIONS, type Rotation } from "./rotation";

const NAMES: Record<Rotation, string> = {
  0: "0°, nicht gedreht",
  90: "90° im Uhrzeigersinn",
  180: "180°, kopfüber",
  270: "270°, also 90° gegen den Uhrzeigersinn",
};

/**
 * A portrait picture with a bar at its top, turned clockwise by rotation:
 * the outline shows upright or across, the bar where the top ends up.
 */
function TurnedPicture({ rotation }: { rotation: Rotation }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      className="size-6 shrink-0"
      style={{ transform: `rotate(${rotation}deg)` }}
    >
      <rect x={7} y={3} width={10} height={18} rx={1.5} />
      <rect x={9.5} y={5.5} width={5} height={1.5} fill="currentColor" />
    </svg>
  );
}

/**
 * Four choices, each showing its result: `picture`, as recorded, turned
 * by the choice, in a square tile; without one a small turned picture
 * outline beside the degrees, in a flat tile.
 */
export function RotationChoice({
  legend,
  value,
  onChoose,
  picture,
}: {
  legend: string;
  value: Rotation;
  onChoose: (value: Rotation) => void;
  picture?: string;
}) {
  const name = useId();
  return (
    <fieldset>
      <legend className="mb-1.5 text-sm">{legend}</legend>
      <div className="grid grid-cols-4 gap-2">
        {ROTATIONS.map((rotation) => (
          <label key={rotation} className="relative">
            <input
              type="radio"
              name={name}
              value={rotation}
              checked={value === rotation}
              onChange={() => onChoose(rotation)}
              aria-label={NAMES[rotation]}
              className="peer sr-only"
            />
            <span
              className={`flex cursor-pointer items-center rounded-lg p-1.5 text-xs text-muted-foreground ring-1 ring-foreground/15 transition-colors peer-checked:bg-primary/15 peer-checked:font-medium peer-checked:text-foreground peer-checked:ring-2 peer-checked:ring-primary peer-focus-visible:ring-3 peer-focus-visible:ring-ring/50 ${picture ? "flex-col gap-1" : "justify-center gap-1.5"}`}
            >
              {picture ? (
                <span
                  aria-hidden
                  className="relative aspect-square w-full overflow-hidden rounded-md bg-muted"
                >
                  <img
                    src={picture}
                    alt=""
                    className="size-full object-cover"
                    style={{
                      transform: `rotate(${rotation}deg)`,
                    }}
                  />
                </span>
              ) : (
                <span aria-hidden>
                  <TurnedPicture rotation={rotation} />
                </span>
              )}
              {rotation}°
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
