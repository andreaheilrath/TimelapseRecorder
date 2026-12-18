import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { makeStore } from "@/app/store";
import { FakeEventSource } from "@/test/events";
import { makeScene } from "@/test/scenes";
import { makeStatus } from "@/test/status";
import { startEvents, useConnection } from "./events";
import { api } from "./generated";

/** Starts the events; `sources` holds every source opened, newest last. */
function connect() {
  const store = makeStore();
  const sources: FakeEventSource[] = [];
  startEvents(store.dispatch, () => {
    sources.push(new FakeEventSource());
    return sources.at(-1) as unknown as EventSource;
  });
  const cached = () => api.endpoints.getStatus.select()(store.getState()).data;
  const cachedScenes = () =>
    api.endpoints.listScenes.select()(store.getState()).data;
  return { source: sources[0], sources, cached, cachedScenes };
}

describe("events", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("writes a status event into the getStatus cache", () => {
    const { source, cached } = connect();
    const status = makeStatus({ last_capture_age_s: 7 });

    source.emit("status", status);

    expect(cached()).toEqual(status);
  });

  it("replaces the cached status with each newer event", () => {
    const { source, cached } = connect();

    source.emit("status", makeStatus({ state: "recording" }));
    source.emit("status", makeStatus({ state: "camera_error" }));

    expect(cached()?.recorder.state).toBe("camera_error");
  });

  it("writes a scenes event into the listScenes cache", () => {
    const { source, cachedScenes } = connect();
    const scenes = [makeScene({ id: "a" }), makeScene({ id: "b" })];
    source.emit("scenes", scenes);
    expect(cachedScenes()).toEqual(scenes);
  });

  it("reopens a closed stream after 3 s and is connected once it opens", () => {
    vi.useFakeTimers();
    const { source, sources } = connect();
    const { result } = renderHook(() => useConnection());
    act(() => source.onopen?.());

    act(() => source.fail(source.CLOSED));
    expect(result.current).toBe("reconnecting");
    vi.advanceTimersByTime(2999);
    expect(sources).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(sources).toHaveLength(2);
    expect(result.current).toBe("reconnecting");
    act(() => sources[1].onopen?.());

    expect(result.current).toBe("connected");
  });

  it("leaves a stream the browser retries itself to the browser", () => {
    vi.useFakeTimers();
    const { source, sources } = connect();

    source.fail(source.CONNECTING);
    vi.advanceTimersByTime(10_000);

    expect(sources).toHaveLength(1);
  });
});
