import { Trash2 } from "lucide-react";
import { useId } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { failureText } from "@/features/recording/errors";
import {
  useDeleteSceneMutation,
  useRestoreSceneMutation,
} from "@/shared/api/enhanced";
import type { SceneSummary } from "@/shared/api/generated";

export const LIVE_NOT_DELETABLE =
  "Die Live-Szene lässt sich nicht löschen, solange die Kamera in sie aufnimmt. Beende zuerst die Aufnahme.";

/**
 * Löschen moves the scene into the trash at once, out of the list and the
 * show, and back to Szenen; the toast offers Rückgängig, and the trash
 * keeps it until purged. The live scene cannot go: the recorder writes
 * into it, and the button says why instead.
 */
export function DeleteScene({ scene }: { scene: SceneSummary }) {
  const [deleteScene, deleting] = useDeleteSceneMutation();
  const undo = useUndoDelete();
  const navigate = useNavigate();
  const hint = useId();

  async function click() {
    if (deleting.isLoading || scene.live) return;
    try {
      const { id } = await deleteScene({
        sceneId: encodeURIComponent(scene.id),
      }).unwrap();
      void navigate("/szenen");
      toast.success(`„${scene.title}“ liegt im Papierkorb.`, {
        action: { label: "Rückgängig", onClick: () => undo(id) },
      });
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  return (
    // Set apart from Speichern, so neither is tapped for the other.
    <div className="space-y-2 pt-4">
      <Button
        type="button"
        variant="outline"
        className="w-full"
        onClick={click}
        aria-disabled={deleting.isLoading || scene.live}
        aria-describedby={hint}
      >
        <Trash2 data-icon="inline-start" />
        Löschen
      </Button>
      <p id={hint} className="text-xs text-muted-foreground">
        {scene.live
          ? LIVE_NOT_DELETABLE
          : "Die Szene kommt in den Papierkorb unter Szenen und lässt sich dort wiederherstellen."}
      </p>
    </div>
  );
}

/** Puts a scene just deleted back; says how it went. */
function useUndoDelete() {
  const [restore] = useRestoreSceneMutation();
  return async (trashId: string) => {
    try {
      await restore({ trashId: encodeURIComponent(trashId) }).unwrap();
      toast.success("Wiederhergestellt.");
    } catch (error) {
      toast.error(failureText(error));
    }
  };
}
