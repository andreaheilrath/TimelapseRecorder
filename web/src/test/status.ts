import type { Status } from "@/shared/api/generated";

/** A healthy status; tests override what they look at. */
export function makeStatus(
  recorder: Partial<Status["recorder"]> = {},
  disk: Partial<Status["disk"]> = {},
): Status {
  return {
    recorder: {
      state: "recording",
      reporting: true,
      live_scene_id: "2026-12-01-garten",
      live_scene_title: "Garten",
      paused: false,
      interval_s: 30,
      last_capture_age_s: 12,
      last_error: null,
      last_error_at: null,
      camera_width: 4056,
      camera_height: 3040,
      ...recorder,
    },
    disk: { free_mb: 12000, min_free_mb: 500, forecast_days: 4.2, ...disk },
    system: {
      cpu_temperature_c: 52.3,
      throttled: null,
      uptime_s: 3600,
      version: "0.1.0+abc1234",
    },
    player: { heartbeat_age_s: 3 },
  };
}
