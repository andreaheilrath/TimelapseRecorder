import { afterEach, describe, expect, it, vi } from "vitest";
import { makeStore } from "@/app/store";
import { fakeServer, json } from "@/test/server";
import { sendPhoneTime } from "./clock";

const NOW_MS = Date.UTC(2026, 6, 4, 14, 32, 5, 123);

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("phone time", () => {
  it("sends the phone's current time once", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW_MS);
    const requests = fakeServer(() => json({ set: true, reason: null }));

    sendPhoneTime(makeStore().dispatch);

    await vi.waitFor(() => expect(requests).toHaveLength(1));
    const [request] = requests;
    expect(request.method).toBe("POST");
    expect(new URL(request.url).pathname).toBe("/api/system/clock");
    expect(await request.json()).toEqual({ unix_ms: NOW_MS });
  });

  it.each([
    ["the network fails", () => Promise.reject(new TypeError("offline"))],
    ["the server answers 500", () => json({ detail: "boom" }, 500)],
    ["the server answers 422", () => json({ detail: [] }, 422)],
  ])("throws nothing and only warns when %s", async (_, respond) => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    fakeServer(respond);

    expect(() => sendPhoneTime(makeStore().dispatch)).not.toThrow();

    await vi.waitFor(() => expect(warn).toHaveBeenCalledOnce());
  });
});
