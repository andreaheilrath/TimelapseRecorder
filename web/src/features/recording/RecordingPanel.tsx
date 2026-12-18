import { Pause } from "lucide-react";
import { type RefObject, useCallback, useEffect, useRef } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { DeleteScene } from "@/features/scenes/DeleteScene";
import { SceneForm } from "@/features/scenes/SceneForm";
import { formatFrames } from "@/features/scenes/format";
import { formatAge, recorderLabel } from "@/features/status/format";
import { StateBadge } from "@/features/status/parts";
import { TONES } from "@/features/status/tones";
import {
  type RecorderStatus,
  type SceneSummary,
  useGetStatusQuery,
  useListScenesQuery,
} from "@/shared/api/generated";
import { RollingText } from "@/shared/motion/RollingText";
import {
  NewRecordingForm,
  PauseButton,
  StopSheet,
  type StopState,
} from "./RecordingControls";
import { formatInterval } from "./interval";
import { liveText } from "./live";

const ERROR_TIME = new Intl.DateTimeFormat("de-DE", {
  day: "numeric",
  month: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const FRAME = "rounded-xl bg-card p-3 ring-1 ring-foreground/10";

/**
 * The recording on the Recorder tab: as it runs or paused (L10), with
 * what can be done with it and its scene's settings, or a form for a new
 * one. Kept current by the event stream.
 */
export function RecordingPanel() {
  const { data, isError } = useGetStatusQuery();
  const liveId = data?.recorder.live_scene_id ?? null;
  const { scene } = useListScenesQuery(undefined, {
    selectFromResult: ({ data: scenes }) => ({
      scene: scenes?.find((candidate) => candidate.id === liveId),
    }),
  });
  const section = useRef<HTMLElement>(null);
  const stopSheet = useStopSheetWatch(liveId);
  const focusIn = useFocusAfter(section, liveId);

  if (!data) {
    return (
      <p className={`${FRAME} text-muted-foreground`}>
        {isError ? "Status nicht erreichbar." : "Lade Status …"}
      </p>
    );
  }
  if (liveId === null) {
    return (
      <section
        ref={section}
        aria-label="Aufnahme"
        data-state="none"
        className="space-y-4"
      >
        <header className="space-y-1">
          <h2 className="font-heading text-lg">Neue Aufnahme</h2>
          <p className="text-sm text-muted-foreground">
            Keine Aufnahme läuft. Nach dem Start nimmt die Kamera in eine neue
            Szene auf.
          </p>
        </header>
        <NewRecordingForm onStarted={() => focusIn("live")} />
      </section>
    );
  }
  // Keyed: another live scene closes every sheet of the one before, so a
  // stop sheet never ends a scene it did not show, and its form starts
  // over.
  return (
    <LiveRecording
      key={liveId}
      id={liveId}
      recorder={data.recorder}
      scene={scene}
      section={section}
      onStopState={stopSheet}
      onStopped={() => focusIn("none")}
    />
  );
}

/**
 * After a stop or start of this phone: focuses the main button of the
 * state that follows, at once or when the event stream brings it.
 * Returns what to call with that state.
 */
function useFocusAfter(
  section: RefObject<HTMLElement | null>,
  liveId: string | null,
) {
  const wanted = useRef<"none" | "live" | null>(null);
  const focus = useCallback(() => {
    const card = section.current;
    if (wanted.current === null || card?.dataset.state !== wanted.current) {
      return;
    }
    card.querySelector<HTMLElement>("[data-main]")?.focus();
    wanted.current = null;
  }, [section]);
  // A wish outlives one change of the live scene, no more: a stop's
  // answer may come while the card still shows the scene, but a later
  // scene ending elsewhere must not move the focus.
  useEffect(() => {
    focus();
    wanted.current = null;
  }, [focus, liveId]);
  return useCallback(
    (state: "none" | "live") => {
      wanted.current = state;
      focus();
    },
    [focus],
  );
}

/**
 * Says so when the live scene changes or ends elsewhere while the stop
 * sheet is open: the sheet just closes. Not when this phone ended it.
 * Returns what the stop sheet reports its state to.
 */
function useStopSheetWatch(liveId: string | null) {
  // The scene whose stop sheet is open, and whether this phone ends it.
  const sheet = useRef<{ id: string; mine: boolean } | null>(null);
  useEffect(() => {
    const open = sheet.current;
    if (open === null || open.id === liveId) return;
    if (!open.mine) toast.info("Die Aufnahme wurde anderswo beendet.");
    sheet.current = null;
  }, [liveId]);
  return useCallback((id: string, state: StopState) => {
    const current = sheet.current?.id === id ? sheet.current : null;
    if (state === "open") sheet.current = { id, mine: false };
    else if (state === "stopping") sheet.current = { id, mine: true };
    // Still open for the same scene: from now on, others may end it.
    else if (state === "failed" && current) sheet.current = { id, mine: false };
    else if (state === "closed" && current) sheet.current = null;
  }, []);
}

function LiveRecording({
  id,
  recorder,
  scene,
  section,
  onStopState,
  onStopped,
}: {
  id: string;
  recorder: RecorderStatus;
  /** Undefined until the scene list is in. */
  scene: SceneSummary | undefined;
  section: RefObject<HTMLElement | null>;
  onStopState: (id: string, state: StopState) => void;
  onStopped: () => void;
}) {
  const title = scene?.title ?? recorder.live_scene_title ?? id;
  const label = recorderLabel(recorder);
  const facts = [
    scene && formatFrames(scene.frame_count),
    recorder.interval_s !== null &&
      `alle ${formatInterval(recorder.interval_s)}`,
    recorder.last_capture_age_s === null
      ? "noch keine Aufnahme"
      : `letzte ${formatAge(recorder.last_capture_age_s)}`,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <section
      ref={section}
      aria-label="Aufnahme"
      data-state="live"
      className="space-y-4"
    >
      <div className={`${FRAME} space-y-3`}>
        <header className="space-y-1">
          <h2 className="font-heading text-lg wrap-anywhere">{title}</h2>
          <p className="flex flex-wrap items-center gap-1">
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
          </p>
          <p className="font-mono text-xs text-muted-foreground">
            <RollingText text={facts} />
          </p>
        </header>
        {/* Only what keeps it from recording; the Status tab has the rest. */}
        {label.tone === "bad" && <StateBadge label={label} />}
        {recorder.last_error !== null && (
          <p className="text-sm wrap-anywhere">
            <span className="text-muted-foreground">Letzter Fehler: </span>
            {recorder.last_error}
            {recorder.last_error_at !== null && (
              <span className="block font-mono text-xs text-muted-foreground">
                {ERROR_TIME.format(new Date(recorder.last_error_at))}
              </span>
            )}
          </p>
        )}
        {/* Two equal columns; at 360 px both labels fit with their icons. */}
        <div className="grid grid-cols-2 gap-2">
          <PauseButton paused={recorder.paused} />
          <StopSheet
            id={id}
            title={title}
            scene={scene}
            captured={recorder.last_capture_age_s !== null}
            onState={(state) => onStopState(id, state)}
            onStopped={onStopped}
          />
        </div>
      </div>
      {scene ? (
        <>
          <SceneForm
            scene={scene}
            intervalS={recorder.interval_s ?? undefined}
          />
          <DeleteScene scene={scene} />
        </>
      ) : (
        <p className="text-muted-foreground">Lade Szene …</p>
      )}
    </section>
  );
}
