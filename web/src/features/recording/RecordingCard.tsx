import { ChevronRight, Pause, Plus } from "lucide-react";
import { Link } from "react-router";
import { Badge } from "@/components/ui/badge";
import { Thumb } from "@/features/scenes/Thumb";
import { formatFrames } from "@/features/scenes/format";
import { recorderLabel } from "@/features/status/format";
import { StateBadge } from "@/features/status/parts";
import { TONES } from "@/features/status/tones";
import {
  type RecorderStatus,
  type SceneSummary,
  useGetStatusQuery,
  useListScenesQuery,
} from "@/shared/api/generated";
import { RollingText } from "@/shared/motion/RollingText";
import { formatInterval } from "./interval";
import { liveText } from "./live";

const FRAME = "rounded-xl bg-card p-2 ring-1 ring-foreground/10";
const LINK =
  "flex min-h-11 items-center gap-3 rounded-lg outline-none focus-visible:ring-3 focus-visible:ring-ring/50";

/**
 * The live slot at the top of the scene list (L1): the recording at a
 * glance, or none. Everything that can be done with it is on the Recorder
 * tab, where this leads. Kept current by the event stream.
 */
export function RecordingCard() {
  const { data, isError } = useGetStatusQuery();
  const liveId = data?.recorder.live_scene_id ?? null;
  const { scene } = useListScenesQuery(undefined, {
    selectFromResult: ({ data: scenes }) => ({
      scene: scenes?.find((candidate) => candidate.id === liveId),
    }),
  });

  return (
    <section aria-label="Aufnahme">
      {!data ? (
        <p className={`${FRAME} text-muted-foreground`}>
          {isError ? "Status nicht erreichbar." : "Lade Status …"}
        </p>
      ) : liveId === null ? (
        <Link
          to="/recorder"
          className={`${LINK} rounded-xl border-2 border-dashed p-2 text-muted-foreground`}
        >
          <span className="flex-1 pl-1">Keine Aufnahme läuft</span>
          <span className="flex items-center gap-1 pr-1 text-sm text-primary">
            <Plus className="size-4" aria-hidden />
            Neue Aufnahme
          </span>
        </Link>
      ) : (
        <LiveCard id={liveId} recorder={data.recorder} scene={scene} />
      )}
    </section>
  );
}

function LiveCard({
  id,
  recorder,
  scene,
}: {
  id: string;
  recorder: RecorderStatus;
  /** Undefined until the scene list is in. */
  scene: SceneSummary | undefined;
}) {
  const title = scene?.title ?? recorder.live_scene_title ?? id;
  const label = recorderLabel(recorder);
  const facts = [
    scene && formatFrames(scene.frame_count),
    recorder.interval_s !== null &&
      `alle ${formatInterval(recorder.interval_s)}`,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <Link to="/recorder" className={`${FRAME} ${LINK}`}>
      {scene ? (
        <Thumb scene={scene} />
      ) : (
        <span className="aspect-video w-28 shrink-0 rounded-md bg-muted" />
      )}
      <span className="min-w-0 flex-1 space-y-1">
        <span className="block truncate font-heading">{title}</span>
        <span className="flex flex-wrap items-center gap-1">
          {recorder.paused ? (
            <Badge className={TONES.warn}>
              <Pause data-icon="inline-start" />
              Pausiert
            </Badge>
          ) : (
            <span className="flex items-center gap-1.5 text-xs">
              <span
                aria-hidden
                className="size-2 rounded-full bg-destructive"
              />
              {liveText(scene)}
            </span>
          )}
          {scene?.hidden && <Badge variant="secondary">ausgeblendet</Badge>}
        </span>
        {facts && (
          <span className="block font-mono text-xs text-muted-foreground">
            <RollingText text={facts} />
          </span>
        )}
        {/* Only that it does not record; the why is on the Recorder tab. */}
        {label.tone === "bad" && (
          <span className="flex">
            <StateBadge label={label} />
          </span>
        )}
      </span>
      <ChevronRight className="size-5 shrink-0 text-muted-foreground" />
    </Link>
  );
}
