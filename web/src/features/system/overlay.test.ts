import { describe, expect, it } from "vitest";
import type { Overlay } from "@/shared/api/generated";
import { withChoice } from "./overlay";

const DEFAULTS: Overlay = {
  title: "never",
  symbol: "on_press",
  progress_bar: "on_press",
  day: "on_press",
  hours: "on_press",
  minutes: "on_press",
};

describe("overlay choice", () => {
  it("sets the element chosen and nothing else", () => {
    expect(withChoice(DEFAULTS, "title", "always")).toEqual({
      overlay: { ...DEFAULTS, title: "always" },
      note: "",
    });
  });

  it("raises the hours with minutes shown more", () => {
    const { overlay, note } = withChoice(DEFAULTS, "minutes", "always");
    expect([overlay.hours, overlay.minutes]).toEqual(["always", "always"]);
    expect(note).toMatch(/^Stunden mit angepasst/);
  });

  it("lowers the minutes with hours shown less", () => {
    const { overlay, note } = withChoice(DEFAULTS, "hours", "never");
    expect([overlay.hours, overlay.minutes]).toEqual(["never", "never"]);
    expect(note).toMatch(/^Minuten mit angepasst/);
  });
});
