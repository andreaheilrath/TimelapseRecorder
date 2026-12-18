import type { Dispatch } from "@reduxjs/toolkit";
import { useSyncExternalStore } from "react";
import { streamedScenes } from "./enhanced";
import { api, type SceneSummary, type Status } from "./generated";

export type Connection = "connected" | "reconnecting";

// The browser retries a dropped stream by itself, but gives up on an HTTP
// error answer, such as the dev proxy's 502 while the backend restarts.
const RETRY_MS = 3000;

let connection: Connection = "reconnecting";
const listeners = new Set<() => void>();

function setConnection(next: Connection) {
  connection = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Whether the event stream is open, for the indicator in the layout. */
export function useConnection(): Connection {
  return useSyncExternalStore(subscribe, () => connection);
}

/**
 * Opens `/api/events` for the app's lifetime and writes each event into
 * the RTK Query cache, so pages read live data through the usual hooks.
 */
export function startEvents(
  dispatch: Dispatch,
  open: (url: string) => EventSource = (url) => new EventSource(url),
): void {
  const source = open("/api/events");
  source.onopen = () => setConnection("connected");
  source.onerror = () => {
    setConnection("reconnecting");
    if (source.readyState === source.CLOSED) {
      setTimeout(() => startEvents(dispatch, open), RETRY_MS);
    }
  };
  source.addEventListener("status", (event) => {
    const status: Status = JSON.parse(event.data);
    dispatch(
      api.util.upsertQueryEntries([
        { endpointName: "getStatus", arg: undefined, value: status },
      ]),
    );
  });
  source.addEventListener("scenes", (event) => {
    const scenes: SceneSummary[] = JSON.parse(event.data);
    dispatch(
      api.util.upsertQueryEntries([
        {
          endpointName: "listScenes",
          arg: undefined,
          value: streamedScenes(scenes),
        },
      ]),
    );
  });
}
