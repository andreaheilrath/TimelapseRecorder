import { describe, expect, it } from "vitest";
import { backOf } from "./tabs";

describe("backOf", () => {
  it.each([
    ["/szenen/garten", { to: "/szenen", label: "Szenen" }],
    ["/system/player", { to: "/system", label: "System" }],
    ["/anleitung", { to: "/", label: "Status" }],
    ["/szenen/garten%20alt", { to: "/szenen", label: "Szenen" }],
  ])("%s leads back to its tab", (path, back) => {
    expect(backOf(path)).toEqual(back);
  });

  it.each(["/", "/szenen", "/recorder", "/system", "/unbekannt/x"])(
    "%s: none",
    (path) => {
      expect(backOf(path)).toBeNull();
    },
  );
});
