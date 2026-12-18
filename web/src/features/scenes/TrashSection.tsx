import { ChevronDown, RotateCcw, Trash2 } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { failureText } from "@/features/recording/errors";
import {
  useEmptyTrashMutation,
  useListTrashQuery,
  usePurgeSceneMutation,
  useRestoreSceneMutation,
} from "@/shared/api/enhanced";
import type { TrashedSceneSummary } from "@/shared/api/generated";
import { FrameThumb } from "./Thumb";
import {
  formatBytes,
  formatFrames,
  trashThumbUrl,
  trashedFacts,
} from "./format";

/**
 * The trash at the end of the Szenen page, shut until opened, and only
 * while it holds scenes. They still take space on the SD card, so the
 * head says how much; Endgültig löschen frees it after asking.
 * `sceneIds`: the scene list's ids, so a delete or restore on another
 * phone shows here too.
 */
export function TrashSection({ sceneIds }: { sceneIds: string }) {
  const { data, refetch } = useListTrashQuery();
  const seen = useRef(sceneIds);
  useEffect(() => {
    if (seen.current === sceneIds) return;
    seen.current = sceneIds;
    void refetch();
  }, [sceneIds, refetch]);
  if (!data || data.scenes.length === 0) return null;
  const count = data.scenes.length;
  return (
    <Collapsible asChild>
      <section aria-label="Papierkorb" className="pt-4">
        <CollapsibleTrigger className="group flex min-h-11 w-full items-center justify-between gap-2 rounded-lg px-1 text-left">
          <span className="flex items-center gap-2">
            <Trash2 aria-hidden className="size-4 text-muted-foreground" />
            <span className="font-heading">Papierkorb</span>
            <span className="font-mono text-xs text-muted-foreground">
              {count === 1 ? "1 Szene" : `${count} Szenen`} ·{" "}
              {formatBytes(data.size_bytes)}
            </span>
          </span>
          <ChevronDown
            aria-hidden
            className="size-4 transition-transform group-data-[state=open]:rotate-180 motion-reduce:transition-none"
          />
        </CollapsibleTrigger>
        <CollapsibleContent>
          <div className="space-y-2 pt-2">
            <p className="px-1 text-xs text-muted-foreground">
              Gelöschte Szenen belegen weiter Platz auf der SD-Karte, zusammen{" "}
              {formatBytes(data.size_bytes)}. Erst endgültig gelöscht ist er
              wieder frei.
            </p>
            <ul className="space-y-2">
              {data.scenes.map((scene) => (
                <TrashedScene key={scene.id} scene={scene} />
              ))}
            </ul>
            {/* One scene has its own Endgültig löschen. */}
            {count > 1 && (
              <EmptyTrash
                ids={data.scenes.map((scene) => scene.id)}
                sizeBytes={data.size_bytes}
              />
            )}
          </div>
        </CollapsibleContent>
      </section>
    </Collapsible>
  );
}

function TrashedScene({ scene }: { scene: TrashedSceneSummary }) {
  const [restore, restoring] = useRestoreSceneMutation();
  const [purge, purging] = usePurgeSceneMutation();
  const busy = restoring.isLoading || purging.isLoading;
  const trashId = encodeURIComponent(scene.id);
  const index = scene.thumb_index;

  async function putBack() {
    if (busy) return;
    try {
      await restore({ trashId }).unwrap();
      toast.success(`„${scene.title}“ ist wieder da.`);
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  async function remove() {
    if (busy) return;
    try {
      await purge({ trashId }).unwrap();
      toast.success(`„${scene.title}“ ist endgültig gelöscht.`);
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  return (
    <li
      aria-busy={busy}
      className="space-y-2 rounded-xl bg-card p-2 ring-1 ring-foreground/10"
    >
      <div className="flex items-center gap-3">
        <FrameThumb
          dimmed
          url={
            index === null
              ? null
              : (width, turn) => trashThumbUrl(scene, index, width, turn)
          }
        />
        <span className="min-w-0 space-y-1">
          <span className="block truncate font-heading">{scene.title}</span>
          <span className="block font-mono text-xs text-muted-foreground">
            {purging.isLoading ? "wird gelöscht …" : trashedFacts(scene)}
          </span>
          {scene.hidden && (
            <span className="flex gap-1">
              <Badge variant="secondary">ausgeblendet</Badge>
            </span>
          )}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-2">
        {scene.readable ? (
          <Button
            type="button"
            variant="outline"
            onClick={putBack}
            aria-disabled={busy}
            aria-label={`„${scene.title}“ wiederherstellen`}
          >
            <RotateCcw data-icon="inline-start" />
            Wiederherstellen
          </Button>
        ) : (
          // Back among the scenes it would be in no list (S10).
          <span className="self-center text-xs text-muted-foreground">
            Unlesbar, nicht wiederherstellbar.
          </span>
        )}
        <Confirm
          trigger="Endgültig löschen"
          label={`„${scene.title}“ endgültig löschen`}
          disabled={busy}
          title={`„${scene.title}“ endgültig löschen?`}
          text={
            <>
              {scene.readable
                ? `Die Szene und ihre ${formatFrames(scene.frame_count)} werden von der SD-Karte gelöscht`
                : "Der Ordner der Szene wird von der SD-Karte gelöscht"}
              {`. Das gibt ${formatBytes(scene.size_bytes)} frei und lässt sich nicht rückgängig machen.`}
            </>
          }
          onConfirm={remove}
        />
      </div>
    </li>
  );
}

/**
 * Removes the scenes listed when the dialog opened, and only those: one
 * deleted meanwhile on another phone was not in the confirmation, though
 * the list behind the dialog shows it.
 */
function EmptyTrash({ ids, sizeBytes }: { ids: string[]; sizeBytes: number }) {
  const [empty, emptying] = useEmptyTrashMutation();
  const [asked, setAsked] = useState({ ids, sizeBytes });
  const count = asked.ids.length;

  async function confirm() {
    if (emptying.isLoading) return;
    try {
      const { ids: removed } = await empty({
        trashIds: { ids: asked.ids },
      }).unwrap();
      // Those still there: another phone may have restored one meanwhile.
      // Not "leer": it may also have added one.
      if (removed.length === 0)
        toast.info("Die Szenen waren schon nicht mehr im Papierkorb.");
      else
        toast.success(
          removed.length === 1
            ? "1 Szene endgültig gelöscht."
            : `${removed.length} Szenen endgültig gelöscht.`,
        );
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  return (
    <Confirm
      trigger={emptying.isLoading ? "Wird geleert …" : "Papierkorb leeren"}
      disabled={emptying.isLoading}
      wide
      title="Papierkorb leeren?"
      text={`Alle ${count} Szenen im Papierkorb werden endgültig von der SD-Karte gelöscht. Das gibt ${formatBytes(asked.sizeBytes)} frei und lässt sich nicht rückgängig machen.`}
      onOpen={() => setAsked({ ids, sizeBytes })}
      onConfirm={confirm}
    />
  );
}

/** A destructive button that asks first, saying it cannot be undone. */
function Confirm({
  trigger,
  label,
  disabled,
  wide = false,
  title,
  text,
  onOpen,
  onConfirm,
}: {
  trigger: string;
  /** The button's name for a screen reader, if the text is not enough. */
  label?: string;
  disabled: boolean;
  wide?: boolean;
  title: string;
  text: ReactNode;
  /** Called as the dialog opens, before it shows. */
  onOpen?: () => void;
  onConfirm: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (next) onOpen?.();
        setOpen(next);
      }}
    >
      <AlertDialogTrigger asChild>
        <Button
          type="button"
          variant="destructive"
          className={wide ? "w-full" : undefined}
          aria-disabled={disabled}
          aria-label={label}
          onClick={(event) => {
            if (disabled) event.preventDefault();
          }}
        >
          {!wide && <Trash2 data-icon="inline-start" />}
          {trigger}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Abbrechen</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onConfirm}>
            Endgültig löschen
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
