import type { SceneSummary } from "@/shared/api/generated";

/** A finished scene of 100 frames; tests override what they look at. */
export function makeScene(fields: Partial<SceneSummary> = {}): SceneSummary {
  return {
    id: "garten",
    title: "Garten",
    description: null,
    order: null,
    live: false,
    live_fresh: false,
    hidden: false,
    tempo: null,
    frame_count: 100,
    real_duration_s: 3 * 86400,
    first_wall: "2026-11-01T08:00:00+01:00",
    first_wall_confirmed: true,
    last_wall: "2026-11-04T08:00:00+01:00",
    last_wall_confirmed: true,
    thumb_index: 99,
    ...fields,
  };
}
