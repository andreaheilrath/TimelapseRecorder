import type { Overlay, Visibility } from "@/shared/api/generated";

/** Step and longest title card the phone sets, in seconds (S6). */
export const PREVIEW_STEP_S = 0.5;
export const PREVIEW_MAX_S = 10;

/** An element of the player's overlay (O10). */
export type Element = keyof Overlay;

const RANK: Record<Visibility, number> = { never: 0, on_press: 1, always: 2 };

/**
 * overlay with element set to value. Minutes never show more than hours:
 * the other one follows, and note says so.
 */
export function withChoice(
  overlay: Overlay,
  element: Element,
  value: Visibility,
): { overlay: Overlay; note: string } {
  const next = { ...overlay, [element]: value };
  if (RANK[next.minutes] <= RANK[next.hours])
    return { overlay: next, note: "" };
  const reason = "Minuten gibt es nur zusammen mit Stunden.";
  if (element === "minutes") {
    return {
      overlay: { ...next, hours: value },
      note: `Stunden mit angepasst: ${reason}`,
    };
  }
  return {
    overlay: { ...next, minutes: next.hours },
    note: `Minuten mit angepasst: ${reason}`,
  };
}
