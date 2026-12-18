import { cn } from "cn";
import type { SceneSummary } from "@/shared/api/generated";
import { useFrameRotation } from "@/shared/rotation";
import { thumbUrl } from "./format";

/**
 * A scene's newest frame, small and turned as the player shows it, or an
 * empty box without frames and while the turn is not known yet.
 */
export function Thumb({ scene }: { scene: SceneSummary }) {
  const index = scene.thumb_index;
  return (
    <FrameThumb
      dimmed={scene.hidden}
      url={
        index === null
          ? null
          : (width, turn) => thumbUrl(scene, index, width, turn)
      }
    />
  );
}

/**
 * A frame as a thumbnail from `url(width, turn)`; an empty box without
 * one and while the player's turn is not known yet.
 */
export function FrameThumb({
  url,
  dimmed = false,
}: {
  url: ((width: 160 | 320, turn: number) => string) | null;
  dimmed?: boolean;
}) {
  const turn = useFrameRotation();
  const box = cn(
    "aspect-video w-28 shrink-0 rounded-md bg-muted object-cover",
    dimmed && "opacity-50",
  );
  if (url === null || turn === undefined) return <span className={box} />;
  return (
    <img
      src={url(160, turn)}
      srcSet={`${url(160, turn)} 160w, ${url(320, turn)} 320w`}
      sizes="7rem"
      loading="lazy"
      alt=""
      className={box}
    />
  );
}
