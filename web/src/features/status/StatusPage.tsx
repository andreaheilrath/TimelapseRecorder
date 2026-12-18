import { cn } from "cn";
import { BookOpen, ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  type RecorderStatus,
  type Status,
  useGetStatusQuery,
} from "@/shared/api/generated";
import { Appear } from "@/shared/motion/Appear";
import { PageRow } from "@/shared/PageRow";
import { RollingText } from "@/shared/motion/RollingText";
import {
  PAUSED,
  forecastText,
  formatAge,
  formatFree,
  formatTemperature,
  playerLabel,
  recorderLabel,
  throttleNote,
  throttleWarning,
} from "./format";
import { Row, StateBadge } from "./parts";
import { TONES } from "./tones";

export function StatusPage() {
  const { data, isError } = useGetStatusQuery();
  if (data) return <StatusView status={data} />;
  return (
    <p className="py-4 text-muted-foreground">
      {isError ? "Status nicht erreichbar." : "Lade Status …"}
    </p>
  );
}

export function StatusView({ status }: { status: Status }) {
  const { disk, system, player } = status;
  const warning = throttleWarning(system.throttled);
  const note = throttleNote(system.throttled);
  return (
    <div className="space-y-4">
      <Appear index={0}>
        <RecorderRow recorder={status.recorder} />
      </Appear>

      <Appear index={1}>
        <Card>
          <CardHeader>
            <CardTitle>Speicher</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="space-y-2">
              <Row term="Frei" mono>
                {disk.free_mb === null ? (
                  "unbekannt"
                ) : (
                  <RollingText text={formatFree(disk.free_mb)} />
                )}
              </Row>
              <Row term="Prognose">{forecastText(status)}</Row>
            </dl>
          </CardContent>
        </Card>
      </Appear>

      <Appear index={2}>
        <Card>
          <CardHeader>
            <CardTitle>System</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {warning !== null && (
              <p role="alert" className={cn("rounded-md p-2", TONES.warn)}>
                Achtung: {warning}
              </p>
            )}
            {note !== null && <p className="text-muted-foreground">{note}</p>}
            <dl className="space-y-2">
              <Row term="Temperatur" mono>
                {system.cpu_temperature_c === null ? (
                  "unbekannt"
                ) : (
                  <RollingText
                    text={formatTemperature(system.cpu_temperature_c)}
                  />
                )}
              </Row>
              <Row term="Player">
                <StateBadge label={playerLabel(player.heartbeat_age_s)} />
              </Row>
              <Row term="Version" mono>
                {system.version}
              </Row>
            </dl>
          </CardContent>
        </Card>
      </Appear>

      <Appear index={3}>
        <PageRow to="/anleitung" icon={BookOpen} title="Anleitung" />
      </Appear>
    </div>
  );
}

/** The recorder at a glance; its details and controls are on its tab. */
function RecorderRow({ recorder }: { recorder: RecorderStatus }) {
  const label = recorderLabel(recorder);
  return (
    <Link
      to="/recorder"
      className="flex min-h-11 items-center gap-3 rounded-xl bg-card p-4 text-sm ring-1 ring-foreground/10 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <span className="min-w-0 flex-1 space-y-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="font-heading text-base">Recorder</span>
          <StateBadge label={label} />
        </span>
        <span className="block text-muted-foreground">
          <CaptureText recorder={recorder} pausedShown={label === PAUSED} />
        </span>
      </span>
      <ChevronRight className="size-5 shrink-0 text-muted-foreground" />
    </Link>
  );
}

function CaptureText({
  recorder,
  pausedShown,
}: {
  recorder: RecorderStatus;
  /** The badge already says Pausiert. */
  pausedShown: boolean;
}) {
  if (recorder.live_scene_id === null) return "keine Live-Szene";
  // Also while the recorder does not run or reports a problem: the scene
  // itself says it is paused.
  const paused = recorder.paused && !pausedShown ? "pausiert · " : "";
  if (recorder.last_capture_age_s === null)
    return `${paused}noch keine Aufnahme`;
  return (
    <>
      {paused}letzte Aufnahme{" "}
      <span className="font-mono">
        <RollingText text={formatAge(recorder.last_capture_age_s)} />
      </span>
    </>
  );
}
