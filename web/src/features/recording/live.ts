import { formatSpan } from "@/features/scenes/format";
import type { SceneSummary } from "@/shared/api/generated";

/** As the display's live preview says it (L5), e.g. `Live · seit 3 Tagen`. */
export function liveText(scene: SceneSummary | undefined): string {
  const seconds = scene?.real_duration_s ?? null;
  return seconds === null ? "Live" : `Live · seit ${formatSpan(seconds, true)}`;
}
