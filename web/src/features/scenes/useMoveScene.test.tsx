import { act, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { Provider } from "react-redux";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import { inOrder } from "@/shared/api/enhanced";
import { startEvents } from "@/shared/api/events";
import { api, useListScenesQuery } from "@/shared/api/generated";
import { FakeEventSource } from "@/test/events";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { useMoveScene } from "./useMoveScene";

const SCENES = [
  makeScene({ id: "live", title: "Bühne", live: true }),
  makeScene({ id: "a", title: "A" }),
  makeScene({ id: "b", title: "B", hidden: true }),
  makeScene({ id: "c", title: "C" }),
];

/**
 * The list as the scenes page reads it, and a mover over it. The server
 * answers a change with `answer` once the test calls `release`; `stream`
 * is the event stream into the same store.
 */
function renderMover(answer: () => Response) {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  const requests = fakeServer(async (request) => {
    if (request.method === "GET") return json(SCENES);
    await held;
    return answer();
  });
  const store = makeStore();
  const stream = new FakeEventSource();
  startEvents(store.dispatch, () => stream as unknown as EventSource);
  function wrapper({ children }: { children: ReactNode }) {
    return (
      <Provider store={store}>
        {children}
        <Toaster />
      </Provider>
    );
  }
  const { result } = renderHook(
    () => {
      const { data = [] } = useListScenesQuery();
      return { ids: data.map(({ id }) => id), ...useMoveScene(data) };
    },
    { wrapper },
  );
  const changes = () => requests.filter(({ method }) => method !== "GET");
  // The store tells its subscribers a batch later; the cache itself is
  // what a stream event wrote.
  const cachedIds = () =>
    api.endpoints.listScenes
      .select()(store.getState())
      .data?.map(({ id }) => id);
  return { result, changes, release, stream, store, cachedIds };
}

const noContent = () => new Response(null, { status: 204 });

const toasts = () =>
  screen.queryAllByText("Die Szenen haben sich geändert.").length;

describe("moving a scene", () => {
  it("sends the whole new order, live and hidden scenes included", async () => {
    const { result, changes, release } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(3, 2));
    release();

    await waitFor(() => expect(changes()).toHaveLength(1));
    const [request] = changes();
    expect([request.method, new URL(request.url).pathname]).toEqual([
      "PUT",
      "/api/scenes/order",
    ]);
    expect(await request.json()).toEqual({ ids: ["live", "a", "c", "b"] });
  });

  it("L1: a scene dropped above the live scene lands right below it", async () => {
    const { result, changes, release } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(2, 0));
    release();

    await waitFor(() => expect(changes()).toHaveLength(1));
    expect(await changes()[0].json()).toEqual({
      ids: ["live", "b", "a", "c"],
    });
  });

  it("L1: the live scene does not move", async () => {
    const { result, changes, release } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(0, 2));
    release();

    expect(changes()).toEqual([]);
    expect(result.current.ids).toEqual(["live", "a", "b", "c"]);
  });

  it("shows the new order before the server answers, one move at a time", async () => {
    const { result, release } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));

    expect(result.current.ids).toEqual(["live", "b", "c", "a"]);
    expect(result.current.moving).toBe(true);

    release();

    await waitFor(() => expect(result.current.moving).toBe(false));
    expect(result.current.ids).toEqual(["live", "b", "c", "a"]);
  });

  it("puts a refused move back and says why", async () => {
    const { result, release } = renderMover(() =>
      json({ detail: "Die Szenen haben sich geändert." }, 409),
    );
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    expect(result.current.ids).toEqual(["live", "b", "c", "a"]);
    release();

    expect(
      await screen.findByText("Die Szenen haben sich geändert."),
    ).not.toBeNull();
    await waitFor(() =>
      expect(result.current.ids).toEqual(["live", "a", "b", "c"]),
    );
    expect(result.current.moving).toBe(false);
  });

  it("keeps the list the stream brought while a refused move was on its way", async () => {
    const { result, release, stream } = renderMover(() =>
      json({ detail: "Die Szenen haben sich geändert." }, 409),
    );
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    // Another phone started a recording: the server sends its fresh list,
    // then refuses the order, and sends that list only this once.
    const fresh = [
      makeScene({ id: "new", title: "Neu", live: true }),
      ...SCENES,
    ].map((scene, index) => ({ ...scene, live: index === 0 }));
    act(() => stream.emit("scenes", fresh));
    const before = toasts();
    release();

    // Sonner keeps the toasts of the tests before: one more is this one's.
    await waitFor(() => expect(toasts()).toBeGreaterThan(before));
    await waitFor(() =>
      expect(result.current.ids).toEqual(["new", "live", "a", "b", "c"]),
    );
    expect(result.current.moving).toBe(false);
  });

  it("keeps the new order when the stream still brings the old one", async () => {
    const { result, release, stream, cachedIds } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    act(() => stream.emit("scenes", SCENES));

    expect(cachedIds()).toEqual(["live", "b", "c", "a"]);
    release();
    await waitFor(() => expect(result.current.moving).toBe(false));
    expect(cachedIds()).toEqual(["live", "b", "c", "a"]);

    // Once the move has settled, the stream's order is taken as it is.
    await act(async () => {});
    act(() => stream.emit("scenes", SCENES));
    expect(cachedIds()).toEqual(["live", "a", "b", "c"]);
  });

  it("takes another phone's order that comes after the server wrote ours", async () => {
    const { result, release, stream, cachedIds } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    const byIds = (ids: string[]) =>
      ids.map((id) => SCENES.find((scene) => scene.id === id)!);
    // The server's list in our order, then another phone's order, then
    // our answer: the hub sends each list only once.
    act(() => stream.emit("scenes", byIds(["live", "b", "c", "a"])));
    act(() => stream.emit("scenes", byIds(["live", "c", "a", "b"])));
    expect(cachedIds()).toEqual(["live", "c", "a", "b"]);
    release();

    await waitFor(() => expect(result.current.moving).toBe(false));
    expect(cachedIds()).toEqual(["live", "c", "a", "b"]);
  });

  it("L1: takes a list with a new live scene that comes while a move is on its way", async () => {
    const { result, release, stream, cachedIds } = renderMover(noContent);
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    // A recording started between the server's listing and its write.
    const fresh = [
      makeScene({ id: "new", title: "Neu", live: true }),
      ...SCENES,
    ].map((scene, index) => ({ ...scene, live: index === 0 }));
    act(() => stream.emit("scenes", fresh));
    expect(cachedIds()).toEqual(["new", "live", "a", "b", "c"]);
    release();

    await waitFor(() => expect(result.current.moving).toBe(false));
    expect(cachedIds()).toEqual(["new", "live", "a", "b", "c"]);
  });

  it("L1: puts a live scene the order does not name first", () => {
    const fresh = [
      makeScene({ id: "new", title: "Neu", live: true }),
      ...SCENES,
    ].map((scene, index) => ({ ...scene, live: index === 0 }));
    expect(inOrder(fresh, ["live", "b", "c", "a"]).map(({ id }) => id)).toEqual(
      ["new", "live", "b", "c", "a"],
    );
  });

  it("does not undo a refused move over a list written meanwhile", async () => {
    const { result, release, store, cachedIds } = renderMover(() =>
      json({ detail: "Die Szenen haben sich geändert." }, 409),
    );
    await waitFor(() => expect(result.current.ids).toHaveLength(4));

    act(() => void result.current.move(1, 3));
    // E.g. the list fetched again after a reconnect, not through the stream.
    const fetched = SCENES.slice(0, 3);
    act(() => {
      store.dispatch(
        api.util.upsertQueryEntries([
          { endpointName: "listScenes", arg: undefined, value: fetched },
        ]),
      );
    });
    const before = toasts();
    release();

    // Sonner keeps the toasts of the tests before: one more is this one's.
    await waitFor(() => expect(toasts()).toBeGreaterThan(before));
    await waitFor(() => expect(result.current.moving).toBe(false));
    expect(cachedIds()).toEqual(["live", "a", "b"]);
  });
});
