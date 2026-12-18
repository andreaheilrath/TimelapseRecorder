import { toast } from "sonner";
import { failureText } from "@/features/recording/errors";
import { useOrderScenesMutation } from "@/shared/api/enhanced";
import type { SceneSummary } from "@/shared/api/generated";
import { droppedOrder } from "./format";

/**
 * Moves a scene from one place in the list to another by sending the
 * whole new order. The list shows it at once (see `enhanced.ts`); a
 * refused move goes back and says why. `moving` is true while one is on
 * its way: the next starts from the order the server has taken.
 */
export function useMoveScene(scenes: SceneSummary[]) {
  const [order, { isLoading: moving }] = useOrderScenesMutation();

  async function move(from: number, to: number) {
    const ids = droppedOrder(scenes, from, to);
    if (ids === null) return;
    try {
      await order({ sceneOrder: { ids } }).unwrap();
    } catch (error) {
      toast.error(failureText(error));
    }
  }

  return { move, moving };
}
