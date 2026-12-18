import { type SceneSummary, api as generated } from "./generated";

// While a new order is on its way: the ids sent, whether the stream has
// shown the server past them, and the last list the stream brought
// meanwhile, as the stream sent it.
let pending: string[] | null = null;
let settled = false;
let streamed: SceneSummary[] | null = null;

/**
 * A scenes event as the cache should take it. The server reads the list
 * before it writes a new order, so while one is on its way an event may
 * still bring the old order: it gets the order sent, and the dropped card
 * does not jump back. An event in the order sent shows the write has
 * happened, and one with other scenes is newer than the list the order was
 * made from: from then on, every event is taken as it is. The hub sends
 * each list only once.
 */
export function streamedScenes(scenes: SceneSummary[]): SceneSummary[] {
  if (pending === null) return scenes;
  streamed = scenes;
  if (settled) return scenes;
  const ids = scenes.map(({ id }) => id);
  if (!sameSet(ids, pending) || ids.every((id, i) => id === pending?.[i])) {
    settled = true;
    return scenes;
  }
  return inOrder(scenes, pending);
}

function sameSet(a: string[], b: string[]): boolean {
  const set = new Set(b);
  return (
    a.length === b.length &&
    set.size === b.length &&
    a.every((id) => set.has(id))
  );
}

/**
 * What codegen cannot say about an endpoint. Hooks of an endpoint listed
 * here are imported from this module, so the enhancement is loaded first.
 */
export const api = generated.enhanceEndpoints({
  // The trash is in no event: what changes it refetches it.
  addTagTypes: ["Trash"],
  endpoints: {
    listTrash: { providesTags: ["Trash"] },
    deleteScene: { invalidatesTags: ["Trash"] },
    restoreScene: { invalidatesTags: ["Trash"] },
    purgeScene: { invalidatesTags: ["Trash"] },
    emptyTrash: { invalidatesTags: ["Trash"] },
    orderScenes: {
      // The list takes the new order at once: a dragged card must not jump
      // back until the event stream brings the order the server keeps.
      async onQueryStarted({ sceneOrder }, { dispatch, queryFulfilled }) {
        const ids = sceneOrder.ids;
        pending = ids;
        settled = false;
        streamed = null;
        const patch = dispatch(
          generated.util.updateQueryData("listScenes", undefined, (scenes) =>
            inOrder(scenes, ids),
          ),
        );
        try {
          await queryFulfilled;
        } catch {
          // The caller shows why. The list goes back to what it was, unless
          // something newer has come meanwhile: the server sends its list
          // before it refuses, and sends it only once.
          const latest = streamed;
          patch.undo({ ifUnchanged: true });
          if (latest !== null) {
            dispatch(
              generated.util.updateQueryData(
                "listScenes",
                undefined,
                () => latest,
              ),
            );
          }
        } finally {
          if (pending === ids) {
            pending = null;
            settled = false;
            streamed = null;
          }
        }
      },
    },
    setPlayer: {
      // A choice shows at once; a failed save puts the old one back.
      async onQueryStarted({ player }, { dispatch, queryFulfilled }) {
        const patch = dispatch(
          generated.util.updateQueryData("getPlayer", undefined, () => player),
        );
        try {
          const { data } = await queryFulfilled;
          dispatch(
            generated.util.updateQueryData("getPlayer", undefined, () => data),
          );
        } catch {
          patch.undo(); // the caller shows why
        }
      },
    },
    resetPlayer: {
      async onQueryStarted(_, { dispatch, queryFulfilled }) {
        try {
          const { data } = await queryFulfilled;
          dispatch(
            generated.util.updateQueryData("getPlayer", undefined, () => data),
          );
        } catch {
          // The caller shows why; the settings stay as they were.
        }
      },
    },
  },
});

export const {
  useOrderScenesMutation,
  useSetPlayerMutation,
  useResetPlayerMutation,
  useListTrashQuery,
  useDeleteSceneMutation,
  useRestoreSceneMutation,
  usePurgeSceneMutation,
  useEmptyTrashMutation,
} = api;

/**
 * The scenes in the order of `ids`. A live scene not named goes first
 * (L1); any other scene not named keeps its place at the end.
 */
export function inOrder(scenes: SceneSummary[], ids: string[]): SceneSummary[] {
  const rank = new Map(ids.map((id, index) => [id, index]));
  const place = (scene: SceneSummary) =>
    rank.get(scene.id) ?? (scene.live ? -1 : ids.length);
  return [...scenes].sort((a, b) => place(a) - place(b));
}
