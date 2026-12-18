import type { RecorderStatus, Status, Throttled } from "@/shared/api/generated";

export type Tone = "ok" | "warn" | "bad" | "neutral";

export type Label = { text: string; tone: Tone };

// The player writes its heartbeat every 5 s; a few missed ones mean it hangs.
export const PLAYER_DEAD_S = 30;

/** The live scene is paused (L10). */
export const PAUSED: Label = { text: "Pausiert", tone: "warn" };

const RECORDER_STATES: Record<string, Label> = {
  recording: { text: "Nimmt auf", tone: "ok" },
  paused: PAUSED,
  no_live_scene: { text: "Keine Aufnahme", tone: "warn" },
  disk_low: { text: "Speicher voll", tone: "bad" },
  disk_error: { text: "Speicher unlesbar", tone: "bad" },
  camera_error: { text: "Kamerafehler", tone: "bad" },
  write_error: { text: "Schreibfehler", tone: "bad" },
  error: { text: "Fehler", tone: "bad" },
  stopped: { text: "Beendet", tone: "warn" },
};

type ThrottleFlag =
  "under_voltage" | "freq_capped" | "throttled" | "soft_temp_limit";

const THROTTLE_FLAGS: [ThrottleFlag, string][] = [
  ["under_voltage", "Unterspannung"],
  ["freq_capped", "Takt begrenzt"],
  ["throttled", "gedrosselt"],
  ["soft_temp_limit", "Temperaturlimit"],
];

const DAY_S = 86400;

/** A span of time, e.g. `12 s`; days take the given singular or plural. */
function span(seconds: number, day: string, days: string): string {
  if (seconds < 60) return `${Math.floor(seconds)} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < DAY_S) return `${Math.floor(seconds / 3600)} h`;
  const count = Math.floor(seconds / DAY_S);
  return `${count} ${count === 1 ? day : days}`;
}

/** How long ago, e.g. `vor 12 s` or `vor 2 Tagen`. */
export function formatAge(seconds: number): string {
  return `vor ${span(seconds, "Tag", "Tagen")}`;
}

/** The recorder's state as a badge. */
export function recorderLabel({
  state,
  reporting,
  paused,
  live_scene_id,
}: RecorderStatus): Label {
  // A clean exit says so itself and then stops rewriting the file.
  if (state === "stopped") return RECORDER_STATES.stopped;
  if (!reporting) return { text: "Recorder antwortet nicht", tone: "bad" };
  // The scene ended, paused or not; the recorder's file follows at its
  // next step.
  if (live_scene_id === null && (state === "paused" || state === "recording")) {
    return RECORDER_STATES.no_live_scene;
  }
  // The scene says so at once; the recorder's file follows at its next step.
  if (paused && state === "recording") return PAUSED;
  // And after the resume, until the recorder's next step.
  if (!paused && state === "paused") return RECORDER_STATES.recording;
  if (state === null) return { text: "Unbekannt", tone: "neutral" };
  // A state of a newer recorder is shown as it is.
  return RECORDER_STATES[state] ?? { text: state, tone: "neutral" };
}

/** How long the disk lasts, or why that is unknown. */
export function forecastText({ disk, recorder }: Status): string {
  if (disk.forecast_days !== null) {
    if (disk.forecast_days <= 0) return "Speicher reicht nicht mehr";
    return `reicht noch für ${span(disk.forecast_days * DAY_S, "Tag", "Tage")}`;
  }
  if (recorder.live_scene_id === null) return "Keine Prognose ohne Live-Szene";
  if (disk.free_mb === null) return "Keine Prognose: freier Speicher unbekannt";
  return "Keine Prognose: noch zu wenige Bilder";
}

/** Free MiB as decimal gigabytes, like the display, e.g. `12,3 GB`. */
export function formatFree(freeMb: number): string {
  return `${((freeMb * 2 ** 20) / 1e9).toFixed(1).replace(".", ",")} GB`;
}

export function formatTemperature(celsius: number): string {
  return `${celsius.toFixed(1).replace(".", ",")} °C`;
}

function throttleTexts(
  throttled: Throttled | null,
  suffix: "" | "_occurred",
): string | null {
  const set = THROTTLE_FLAGS.filter(
    ([flag]) => throttled?.[`${flag}${suffix}`],
  );
  return set.length ? set.map(([, text]) => text).join(", ") : null;
}

/** What throttles the Pi now; null if nothing does or it is unknown. */
export function throttleWarning(throttled: Throttled | null): string | null {
  return throttleTexts(throttled, "");
}

/**
 * What throttled the Pi since boot, even briefly: vcgencmd sees a current
 * flag only at the moment it runs, so a short under-voltage dip shows here.
 */
export function throttleNote(throttled: Throttled | null): string | null {
  const texts = throttleTexts(throttled, "_occurred");
  return texts && `Seit dem Start aufgetreten: ${texts}`;
}

/** Whether the player runs, from its heartbeat age. */
export function playerLabel(heartbeatAgeS: number | null): Label {
  if (heartbeatAgeS === null) {
    return { text: "Player antwortet nicht", tone: "bad" };
  }
  if (heartbeatAgeS > PLAYER_DEAD_S) {
    return {
      text: `Player antwortet nicht (zuletzt ${formatAge(heartbeatAgeS)})`,
      tone: "bad",
    };
  }
  return { text: "Player läuft", tone: "ok" };
}
