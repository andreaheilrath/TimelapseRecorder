import { Pause, Play, Plus, Square } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { sceneFacts } from "@/features/scenes/format";
import {
  type SceneSummary,
  usePauseRecordingMutation,
  useResumeRecordingMutation,
  useStartRecordingMutation,
  useStopRecordingMutation,
} from "@/shared/api/generated";
import { type FieldErrors, failureText, submitted } from "./errors";
import {
  DescriptionField,
  FormSheet,
  IntervalField,
  TitleField,
} from "./fields";
import { fromSeconds, toSeconds } from "./interval";

// The new state reaches the page through the event stream, which the
// server updates before it answers.

/** Pausieren, or Fortsetzen while paused (L10). */
export function PauseButton({ paused }: { paused: boolean }) {
  const [pause, pausing] = usePauseRecordingMutation();
  const [resume, resuming] = useResumeRecordingMutation();
  const busy = pausing.isLoading || resuming.isLoading;

  async function click() {
    if (busy) return;
    try {
      await (paused ? resume() : pause()).unwrap();
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  // aria-disabled, not disabled: the one button stays and keeps the focus
  // while it turns from Pausieren into Fortsetzen and back.
  if (paused) {
    return (
      <Button onClick={click} aria-disabled={busy} data-main>
        <Play data-icon="inline-start" />
        Fortsetzen
      </Button>
    );
  }
  return (
    <Button variant="outline" onClick={click} aria-disabled={busy} data-main>
      <Pause data-icon="inline-start" />
      Pausieren
    </Button>
  );
}

/** What the stop sheet is doing, for the card (see RecordingCard). */
export type StopState = "open" | "stopping" | "failed" | "closed";

/**
 * Ending asks first and is the last chance to name the scene: title,
 * description and visibility go with the stop in one request (L11).
 */
export function StopSheet({
  id: liveId,
  title: liveTitle,
  scene,
  captured,
  onState,
  onStopped,
}: {
  /** The live scene's id: the stop ends this one or none (409). */
  id: string;
  title: string;
  /** The live scene as the list has it; undefined until the list is in. */
  scene: SceneSummary | undefined;
  /**
   * The status knows of a frame of this scene (last_capture_age_s): what
   * tells a scene with frames while the list is not in.
   */
  captured: boolean;
  onState: (state: StopState) => void;
  /** After the stop worked, to move the focus on. */
  onStopped: () => void;
}) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(liveTitle);
  const [description, setDescription] = useState("");
  const [shown, setShown] = useState(true);
  // The fields as the sheet showed them when it opened.
  const [initial, setInitial] = useState({ title, description, shown });
  const [errors, setErrors] = useState<FieldErrors>({});
  const [stop, { isLoading }] = useStopRecordingMutation();
  const switchId = useId();

  function openChange(next: boolean) {
    // Starts from the scene as it is now.
    if (next) {
      const fields = {
        title: scene?.title ?? liveTitle,
        description: scene?.description ?? "",
        shown: !(scene?.hidden ?? false),
      };
      setTitle(fields.title);
      setDescription(fields.description);
      setShown(fields.shown);
      setInitial(fields);
      setErrors({});
    }
    onState(next ? "open" : "closed");
    setOpen(next);
  }

  async function submit() {
    // Only what the user changed: the server keeps the rest as stored,
    // also when the list was not in or another phone edited the scene.
    const request = stop({
      body: {
        scene: liveId,
        ...(title !== initial.title && { title }),
        ...(description !== initial.description && { description }),
        ...(shown !== initial.shown && { hidden: !shown }),
      },
    });
    onState("stopping");
    if (!(await submitted(request, setErrors))) {
      onState("failed");
      return;
    }
    const { id } = await request.unwrap();
    const name = `„${title.trim()}“`;
    // Whether it has frames; null while neither the list nor the status
    // tells (no list, and no frame since the recorder took the scene up).
    const frames = scene ? scene.frame_count > 0 : captured || null;
    if (frames === false) {
      // A scene without frames is not listed, so there is nothing to open.
      toast.success(`${name} ist ohne Bilder beendet.`);
    } else if (frames === null) {
      // Perhaps not listed: no place to name and nothing sure to open.
      toast.success(`${name} ist beendet.`);
    } else {
      // L11: the ended scene comes first, and no scene is live now.
      toast.success(
        shown
          ? `${name} ist jetzt Szene 1.`
          : `${name} ist gespeichert und ausgeblendet.`,
        {
          action: {
            label: "Öffnen",
            onClick: () => navigate(`/szenen/${encodeURIComponent(id)}`),
          },
        },
      );
    }
    onState("closed");
    setOpen(false);
    onStopped();
  }

  return (
    <FormSheet
      trigger={
        <Button variant="destructive">
          <Square data-icon="inline-start" />
          Beenden
        </Button>
      }
      title="Aufnahme beenden"
      description={
        <>
          {scene && (
            <span className="block font-mono">{sceneFacts(scene)}</span>
          )}
          Danach nimmt die Szene keine Bilder mehr auf.
        </>
      }
      submitLabel="Beenden und speichern"
      submitIcon={Square}
      submitVariant="destructive"
      cancelLabel="Abbrechen"
      busy={isLoading}
      open={open}
      onOpenChange={openChange}
      onSubmit={submit}
    >
      <TitleField
        value={title}
        onChange={setTitle}
        error={errors.title}
        required
      />
      <DescriptionField
        value={description}
        onChange={setDescription}
        error={errors.description}
      />
      {/* The whole row toggles: a 44 px target for the small switch. */}
      <Label
        htmlFor={switchId}
        className="flex min-h-11 items-center justify-between gap-4"
      >
        In der Wiedergabe zeigen
        <Switch id={switchId} checked={shown} onCheckedChange={setShown} />
      </Label>
    </FormSheet>
  );
}

/**
 * Start a live scene; offered only while none is live, under the live
 * picture, so the camera can be aimed first.
 */
export function NewRecordingForm({
  onStarted,
}: {
  /** After the start worked, to move the focus on. */
  onStarted: () => void;
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  // 30 s, the recorder's default.
  const [interval, setIntervalInput] = useState(() => fromSeconds(30));
  const [errors, setErrors] = useState<FieldErrors>({});
  const [start, { isLoading }] = useStartRecordingMutation();

  async function submit(event: FormEvent) {
    event.preventDefault();
    // Sent once: a second tap or Enter while the first is under way.
    if (isLoading) return;
    const request = start({
      newRecording: { title, description, interval_s: toSeconds(interval) },
    });
    if (!(await submitted(request, setErrors))) return;
    toast.success(`Aufnahme „${title.trim()}“ läuft.`);
    setTitle("");
    setDescription("");
    setIntervalInput(fromSeconds(30));
    setErrors({});
    onStarted();
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      <TitleField
        value={title}
        onChange={setTitle}
        error={errors.title}
        required
      />
      <DescriptionField
        value={description}
        onChange={setDescription}
        error={errors.description}
      />
      <IntervalField
        value={interval}
        onChange={setIntervalInput}
        error={errors.interval_s}
      />
      {/* aria-disabled, not disabled: the button keeps the focus while
          busy and after the server refused. */}
      <Button
        type="submit"
        aria-disabled={isLoading}
        className="w-full"
        data-main
      >
        <Plus data-icon="inline-start" />
        Aufnahme starten
      </Button>
    </form>
  );
}
