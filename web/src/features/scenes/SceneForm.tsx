import { type FormEvent, useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { type FieldErrors, submitted } from "@/features/recording/errors";
import {
  DescriptionField,
  IntervalField,
  TitleField,
} from "@/features/recording/fields";
import {
  formatInterval,
  fromSeconds,
  toSeconds,
} from "@/features/recording/interval";
import {
  type SceneChange,
  type SceneSummary,
  useChangeIntervalMutation,
  useChangeSceneMutation,
} from "@/shared/api/generated";
import { TempoField } from "./TempoField";

function fieldsOf(scene: SceneSummary) {
  return {
    title: scene.title,
    description: scene.description ?? "",
    hidden: scene.hidden,
    tempo: scene.tempo,
  };
}

/**
 * Title, description, tempo and visibility of a scene; for the live scene also
 * its interval (`intervalS`, as the recorder reports it). One Speichern
 * sends what was edited here, and only that, so a change another phone
 * made to the other fields survives; those follow it while not edited.
 */
export function SceneForm({
  scene,
  intervalS,
}: {
  scene: SceneSummary;
  /** The live scene's interval; without it the form has no interval. */
  intervalS?: number;
}) {
  const live = fieldsOf(scene);
  // The scene as last seen in the list; compared with live, not with
  // saved, so a save of our own does not count as a change from elsewhere.
  const [seen, setSeen] = useState(live);
  // What this phone last loaded or saved.
  const [saved, setSaved] = useState(live);
  const [title, setTitle] = useState(live.title);
  const [description, setDescription] = useState(live.description);
  const [shown, setShown] = useState(!live.hidden);
  const [tempo, setTempo] = useState(live.tempo);
  // The same for the interval, in seconds; the field keeps its text.
  const [seenInterval, setSeenInterval] = useState(intervalS);
  const [savedInterval, setSavedInterval] = useState(intervalS);
  const [interval, setIntervalInput] = useState(() =>
    fromSeconds(intervalS ?? 30),
  );
  // A new field when the interval follows another phone: it picks its
  // chip or Eigenes from the value it starts with.
  const [intervalKey, setIntervalKey] = useState(0);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [changeScene, sceneState] = useChangeSceneMutation();
  const [changeInterval, intervalState] = useChangeIntervalMutation();
  const busy = sceneState.isLoading || intervalState.isLoading;
  const switchId = useId();

  // Another phone changed the scene: fields not edited here follow it.
  if (
    live.title !== seen.title ||
    live.description !== seen.description ||
    live.hidden !== seen.hidden ||
    live.tempo !== seen.tempo
  ) {
    setSeen(live);
    setSaved(live);
    if (title === saved.title) setTitle(live.title);
    if (description === saved.description) setDescription(live.description);
    if (shown === !saved.hidden) setShown(!live.hidden);
    if (tempo === saved.tempo) setTempo(live.tempo);
  }
  if (intervalS !== seenInterval) {
    setSeenInterval(intervalS);
    setSavedInterval(intervalS);
    if (intervalS !== undefined && toSeconds(interval) === savedInterval) {
      setIntervalInput(fromSeconds(intervalS));
      setIntervalKey((key) => key + 1);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    // Sent once: a second tap or Enter while the first is under way.
    if (busy) return;
    const edited = { title, description, hidden: !shown, tempo };
    const sceneChange: SceneChange = {};
    if (edited.title !== saved.title) sceneChange.title = edited.title;
    if (edited.description !== saved.description)
      sceneChange.description = edited.description;
    if (edited.hidden !== saved.hidden) sceneChange.hidden = edited.hidden;
    if (edited.tempo !== saved.tempo) sceneChange.tempo = edited.tempo;
    const seconds = toSeconds(interval);
    const retime = intervalS !== undefined && seconds !== savedInterval;
    const changed = Object.keys(sceneChange).length > 0;
    if (!changed && !retime) {
      setErrors({});
      toast.info("Nichts geändert.");
      return;
    }
    // Both requests' field errors, shown together.
    let refused: FieldErrors = {};
    const collect = (found: FieldErrors) => {
      refused = { ...refused, ...found };
    };
    let ok = true;
    if (changed) {
      const request = changeScene({ sceneId: scene.id, sceneChange });
      if (await submitted(request, collect)) setSaved(edited);
      else ok = false;
    }
    if (retime) {
      const request = changeInterval({
        intervalChange: { interval_s: seconds },
      });
      if (await submitted(request, collect)) setSavedInterval(seconds);
      else ok = false;
    }
    setErrors(refused);
    if (!ok) return;
    toast.success(
      retime
        ? `Gespeichert. Intervall jetzt ${formatInterval(seconds)}.`
        : "Gespeichert.",
    );
  }

  return (
    <form onSubmit={save} noValidate className="space-y-4">
      <TitleField value={title} onChange={setTitle} error={errors.title} />
      <DescriptionField
        value={description}
        onChange={setDescription}
        error={errors.description}
      />
      <TempoField
        value={tempo}
        onChange={setTempo}
        frameCount={scene.frame_count}
        error={errors.tempo}
      />
      {intervalS !== undefined && (
        <div className="space-y-2">
          <IntervalField
            key={intervalKey}
            value={interval}
            onChange={setIntervalInput}
            error={errors.interval_s}
          />
          <p className="text-xs text-muted-foreground">
            Ein neues Intervall gilt nach dem nächsten Bild.
          </p>
        </div>
      )}
      {/* The whole row toggles: a 44 px target for the small switch. */}
      <Label
        htmlFor={switchId}
        className="flex min-h-11 items-center justify-between gap-4"
      >
        <span>
          In der Wiedergabe zeigen
          {scene.live && (
            <span className="block text-xs text-muted-foreground">
              Ausgeblendet nimmt die Live-Szene trotzdem weiter auf.
            </span>
          )}
        </span>
        <Switch id={switchId} checked={shown} onCheckedChange={setShown} />
      </Label>
      {/* aria-disabled, not disabled: the button keeps the focus while
          busy and after the server refused. */}
      <Button type="submit" aria-disabled={busy} className="w-full">
        Speichern
      </Button>
    </form>
  );
}
