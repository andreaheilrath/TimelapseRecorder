import { describe, expect, it } from "vitest";
import { makeScene } from "@/test/scenes";
import {
  droppedOrder,
  dropMove,
  formatBytes,
  formatSpan,
  moved,
  sceneFacts,
  thumbUrl,
} from "./format";

const WITH_LIVE = [
  makeScene({ id: "live", live: true }),
  makeScene({ id: "a" }),
  makeScene({ id: "b", hidden: true }),
  makeScene({ id: "c" }),
];

describe("scene format", () => {
  it.each([
    [7 * 86400, 12400, "7 Tage · 12.400 Bilder"],
    [3 * 3600, 1, "3 Stunden · 1 Bild"],
    [null, 100, "100 Bilder"],
  ])("%s s and %s frames read %s", (seconds, count, text) => {
    const scene = makeScene({ real_duration_s: seconds, frame_count: count });
    expect(sceneFacts(scene)).toBe(text);
  });

  it.each([
    [0, "1 Sekunde"],
    [90, "90 Sekunden"],
    [150, "3 Minuten"],
    [86400, "24 Stunden"],
    [2 * 86400, "2 Tage"],
  ])("says %s s like the display: %s", (seconds, text) => {
    expect(formatSpan(seconds)).toBe(text);
  });

  it.each([
    [0, "1 Sekunde"],
    [150, "3 Minuten"],
    [86400, "24 Stunden"],
    [3 * 86400, "3 Tagen"],
  ])("L5: says %s s after seit like the display: %s", (seconds, text) => {
    expect(formatSpan(seconds, true)).toBe(text);
  });

  it("tells a scene recreated under the same id by its thumbnail URL", () => {
    const old = makeScene({ first_wall: "2026-11-01T08:00:00+01:00" });
    const recreated = makeScene({ first_wall: "2026-12-01T08:00:00+01:00" });

    expect(thumbUrl(old, 0, 160)).not.toBe(thumbUrl(recreated, 0, 160));
  });

  it("moves one id and keeps the others in order", () => {
    expect(moved(["live", "a", "b", "c"], 3, 2)).toEqual([
      "live",
      "a",
      "c",
      "b",
    ]);
  });

  it.each([
    [3, 1, ["live", "c", "a", "b"]],
    [1, 3, ["live", "b", "c", "a"]],
    // S11: a hidden scene moves like any other.
    [2, 3, ["live", "a", "c", "b"]],
    // L1: nothing lands above the live scene.
    [3, 0, ["live", "c", "a", "b"]],
    [1, 0, null],
    // L1: the live scene does not move.
    [0, 2, null],
    [2, 2, null],
  ])("L1: a drop from %s to %s gives %j", (from, to, ids) => {
    expect(droppedOrder(WITH_LIVE, from, to)).toEqual(ids);
  });

  it("moves to the very top when no scene is live", () => {
    const scenes = WITH_LIVE.map((scene) => ({ ...scene, live: false }));
    expect(droppedOrder(scenes, 2, 0)).toEqual(["b", "live", "a", "c"]);
  });

  it("maps a drop below the live scene into the whole list", () => {
    // "c" is sortable 2 (after "a", "b"); dropped on sortable 0.
    expect(dropMove(WITH_LIVE, "c", 0)).toEqual({ from: 3, to: 1 });
  });

  it("maps a drop with no live scene from the top", () => {
    const scenes = WITH_LIVE.map((scene) => ({ ...scene, live: false }));
    expect(dropMove(scenes, "c", 0)).toEqual({ from: 3, to: 0 });
  });

  it("finds the dragged scene in the list as it is now, not where it started", () => {
    // The drag began over live, a, b, c, d, e with "d" at sortable 2; then
    // another phone stopped the recording, so no scene is live any more.
    const now = ["live", "a", "b", "c", "d", "e"].map((id) =>
      makeScene({ id }),
    );
    const step = dropMove(now, "d", 0);
    expect(step).toEqual({ from: 4, to: 0 });
    expect(droppedOrder(now, step!.from, step!.to)).toEqual([
      "d",
      "live",
      "a",
      "b",
      "c",
      "e",
    ]);
  });

  it("moves nothing when the dragged scene is gone", () => {
    expect(dropMove(WITH_LIVE, "gone", 0)).toBeNull();
  });
});

describe("formatBytes", () => {
  it.each([
    [0, "0 kB"],
    [1, "0,1 kB"],
    [450_000, "450 kB"],
    [4_230_000, "4,2 MB"],
    [310_400_000, "310 MB"],
    [1_249_000_000, "1,2 GB"],
    [32_000_000_000, "32 GB"],
  ])("%d bytes: %s", (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text);
  });
});
