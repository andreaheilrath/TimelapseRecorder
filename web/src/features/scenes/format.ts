import type { SceneSummary, TrashedSceneSummary } from "@/shared/api/generated";

const HOUR_S = 3600;
const DAY_S = 86400;

// As the display's preview card says it (view.py): the same scene reads
// the same on the phone and on the screen.
const UNITS: [
  below: number,
  unit: number,
  one: string,
  many: string,
  manyDative: string,
][] = [
  [2 * 60, 1, "Sekunde", "Sekunden", "Sekunden"],
  [2 * HOUR_S, 60, "Minute", "Minuten", "Minuten"],
  [2 * DAY_S, HOUR_S, "Stunde", "Stunden", "Stunden"],
  [Infinity, DAY_S, "Tag", "Tage", "Tagen"],
];

const NUMBER = new Intl.NumberFormat("de-DE");

/** A recorded span, e.g. `7 Tage`, or `7 Tagen` after `seit`; never zero. */
export function formatSpan(seconds: number, dative = false): string {
  const [, unit, one, many, manyDative] = UNITS.find(
    ([below]) => seconds < below,
  )!;
  const count = Math.max(1, Math.floor(seconds / unit + 0.5));
  if (count === 1) return `1 ${one}`;
  return `${count} ${dative ? manyDative : many}`;
}

/** A number of frames, e.g. `12.400 Bilder`. */
export function formatFrames(count: number): string {
  return `${NUMBER.format(count)} ${count === 1 ? "Bild" : "Bilder"}`;
}

const BYTES = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });

/**
 * Space on the SD card in decimal units, as the status page counts it:
 * `850 kB`, `4,2 MB`, `310 MB`, `1,2 GB`.
 */
export function formatBytes(bytes: number): string {
  const [unit, size] =
    bytes >= 1e9 ? ["GB", 1e9] : bytes >= 1e6 ? ["MB", 1e6] : ["kB", 1e3];
  const value = bytes / size;
  const shown = value >= 10 ? Math.round(value) : value;
  return `${BYTES.format(Math.max(shown, bytes > 0 ? 0.1 : 0))} ${unit}`;
}

/** What a scene in the trash holds, e.g. `12.400 Bilder · 1,2 GB`. */
export function trashedFacts(scene: TrashedSceneSummary): string {
  const size = formatBytes(scene.size_bytes);
  return scene.readable
    ? `${formatFrames(scene.frame_count)} · ${size}`
    : `unlesbar · ${size}`;
}

/** A trashed scene's newest frame, as thumbUrl() gives a scene's. */
export function trashThumbUrl(
  scene: TrashedSceneSummary,
  index: number,
  width: 160 | 320,
  turn = 0,
): string {
  const turned = turn ? `&turn=${turn}` : "";
  return `/api/trash/${encodeURIComponent(scene.id)}/frames/${index}/thumb?w=${width}${turned}`;
}

/** What a scene holds, e.g. `7 Tage · 12.400 Bilder`. */
export function sceneFacts(scene: SceneSummary): string {
  const frames = formatFrames(scene.frame_count);
  return scene.real_duration_s === null
    ? frames
    : `${formatSpan(scene.real_duration_s)} · ${frames}`;
}

/**
 * Frame `index` of a scene turned clockwise by `turn` degrees, as the
 * player turns frames, and scaled down by the server to at least `width`
 * pixels. The phone keeps it for good, so `v` tells a scene recreated
 * under the same id from the old one: its first frame was taken later.
 */
export function thumbUrl(
  scene: SceneSummary,
  index: number,
  width: 160 | 320,
  turn = 0,
): string {
  const turned = turn ? `&turn=${turn}` : "";
  const url = `/api/scenes/${encodeURIComponent(scene.id)}/frames/${index}/thumb?w=${width}${turned}`;
  return scene.first_wall === null
    ? url
    : `${url}&v=${Date.parse(scene.first_wall)}`;
}

/** The ids with the one at `from` moved to `to`. */
export function moved(ids: string[], from: number, to: number): string[] {
  const next = [...ids];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

/**
 * The ids after a drag from `from` to `to`, or null when the order stays.
 * L1: the live scene stays first, so nothing lands above it and it does
 * not move itself.
 */
export function droppedOrder(
  scenes: SceneSummary[],
  from: number,
  to: number,
): string[] | null {
  const first = scenes[0]?.live ? 1 : 0;
  const target = Math.max(to, first);
  if (from < first || target === from) return null;
  return moved(
    scenes.map((scene) => scene.id),
    from,
    target,
  );
}

/**
 * Where a drop moves a scene in the whole list, or null when the dragged
 * scene is gone. The sortables count from the scene after a live one;
 * `from` is looked up by id in the list as it is now, so a list that
 * changed during the drag never moves another scene.
 */
export function dropMove(
  scenes: SceneSummary[],
  sourceId: string,
  targetIndex: number,
): { from: number; to: number } | null {
  const from = scenes.findIndex((scene) => scene.id === sourceId);
  if (from === -1) return null;
  const first = scenes[0]?.live ? 1 : 0;
  return { from, to: first + targetIndex };
}

/** What identifies the list for a drag: its ids in order, and which is live. */
export function listSignature(scenes: SceneSummary[]): string {
  return JSON.stringify(scenes.map(({ id, live }) => [id, live]));
}
