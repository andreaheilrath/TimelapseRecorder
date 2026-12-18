import type { FetchBaseQueryError } from "@reduxjs/toolkit/query";
import { cn } from "cn";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { formatAge } from "@/features/status/format";
import {
  type Preview,
  useRequestPreviewMutation,
} from "@/shared/api/generated";
import { RotationChoice } from "@/shared/RotationChoice";
import type { Rotation } from "@/shared/rotation";

// The recorder writes a picture about once a second while asked.
const POLL_MS = 1000;
// Older than a few pictures: the recorder has stopped sending new ones.
const STALE_AFTER_S = 5;
// A request still open after this is given up, so polling goes on.
const REQUEST_TIMEOUT_MS = 5000;

type Note = { text: string; bad: boolean };

/** The server's text for an HTTP error; no answer means no connection. */
function failureText(error: unknown): string {
  const { status, data } = error as FetchBaseQueryError;
  if (typeof status !== "number")
    return "Die Zeitmaschine ist nicht erreichbar.";
  const detail = (data as { detail?: unknown } | undefined)?.detail;
  return typeof detail === "string"
    ? detail
    : "Fehler beim Anfordern des Bildes.";
}

/** Why there is no current picture, or null if there should be one. */
function previewNote(
  preview: Preview | null,
  failure: string | null,
): Note | null {
  if (failure !== null) return { text: failure, bad: true };
  if (preview === null) return { text: "Lade Kamerabild …", bad: false };
  const { reporting, recorder_state: state } = preview;
  if (!reporting || state === "stopped") {
    return {
      text: "Der Recorder läuft nicht, deshalb gibt es kein Kamerabild.",
      bad: true,
    };
  }
  if (state === "camera_error") {
    return {
      text: "Kamerafehler: Die Kamera liefert kein Bild. Ist sie angeschlossen?",
      bad: true,
    };
  }
  if (!preview.available)
    return { text: "Warte auf das erste Bild …", bad: false };
  return null;
}

/**
 * Asks the recorder for the live picture every second, but only while
 * someone looks: not while the tab is hidden, not after leaving the page.
 * The recorder stops the preview 10 s after the last request.
 *
 * The picture's age counts from when its request was sent, so the wait
 * for the answer is counted too (at most a round trip too old, the safe
 * side), and it turns stale while requests hang. A poll waits for the
 * last one, so requests do not pile up and answers arrive in order; one
 * open for 5 s is aborted and fails like a lost connection.
 */
function usePreview() {
  const [request] = useRequestPreviewMutation();
  const [preview, setPreview] = useState<Preview | null>(null);
  const [sentAt, setSentAt] = useState(0);
  const [now, setNow] = useState(Date.now);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    let waiting = false;
    function poll() {
      setNow(Date.now());
      if (waiting) return;
      waiting = true;
      const sent = Date.now();
      const pending = request();
      const timeout = setTimeout(() => pending.abort(), REQUEST_TIMEOUT_MS);
      pending
        .unwrap()
        .then(
          (next) => {
            setPreview(next);
            setSentAt(sent);
            setFailure(null);
          },
          (error) => setFailure(failureText(error)),
        )
        .finally(() => {
          clearTimeout(timeout);
          waiting = false;
        });
    }
    function follow() {
      clearInterval(timer);
      timer = undefined;
      if (document.visibilityState === "visible") {
        poll();
        timer = setInterval(poll, POLL_MS);
      }
    }
    follow();
    document.addEventListener("visibilitychange", follow);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", follow);
    };
  }, [request]);

  const ageS =
    preview?.age_s == null
      ? null
      : preview.age_s + Math.max(0, now - sentAt) / 1000;
  return { preview, ageS, failure };
}

/**
 * The live camera picture turned as the player turns frames, asked for
 * while this is shown, or why there is none; with `onTurn`, below it the
 * four ways to turn it, each showing the picture so turned.
 */
export function LivePicture({
  turn = 0,
  onTurn,
}: {
  turn?: Rotation;
  onTurn?: (turn: Rotation) => void;
}) {
  const { preview, ageS, failure } = usePreview();
  const note = previewNote(preview, failure);
  const shown = preview?.available && ageS !== null;
  // A new index names a new picture, a new turn turns it; neither loads
  // a picture already loaded again. The choices turn the picture as
  // recorded themselves, so none shows the old turn while the new loads.
  const recorded = `/api/camera/preview.jpg?i=${preview?.preview_index ?? 0}`;
  const src = turn ? `${recorded}&turn=${turn}` : recorded;
  return (
    <section aria-label="Kamerabild" className="space-y-2">
      {note !== null && (
        <p
          role={note.bad ? "alert" : "status"}
          className={cn(
            "rounded-md p-2",
            note.bad
              ? "bg-destructive/15 text-destructive"
              : "text-muted-foreground",
          )}
        >
          {note.text}
        </p>
      )}
      {shown && <Picture src={src} ageS={ageS} />}
      {onTurn && (
        <div className="space-y-1.5 pt-2">
          <RotationChoice
            legend="Kamerabild drehen"
            value={turn}
            onChoose={onTurn}
            picture={shown ? recorded : undefined}
          />
          <p className="text-xs text-muted-foreground">
            Wähle das Bild, das aufrecht steht. Player, Kamerabild und
            Szenenbilder drehen es gleich; die Aufnahme selbst bleibt, wie die
            Kamera sie liefert.
          </p>
        </div>
      )}
    </section>
  );
}

function Picture({ src, ageS }: { src: string; ageS: number }) {
  const stale = ageS > STALE_AFTER_S;
  return (
    <figure className="space-y-2">
      <img
        src={src}
        alt="Kamerabild"
        // A picture turned upright may be tall: it leaves room for the rest.
        className={cn(
          "max-h-[60svh] w-full rounded-md bg-muted object-contain",
          stale && "opacity-50",
        )}
      />
      <figcaption className="flex items-center justify-between gap-2 text-sm">
        <span className="font-mono text-muted-foreground">
          {formatAge(Math.max(0, ageS))}
        </span>
        {stale && (
          <Badge className="bg-primary/15 text-primary">Veraltet</Badge>
        )}
      </figcaption>
    </figure>
  );
}
