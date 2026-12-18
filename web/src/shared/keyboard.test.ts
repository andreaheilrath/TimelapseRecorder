import { describe, expect, it } from "vitest";
import { keyboardInset } from "./keyboard";

describe("keyboard inset", () => {
  it("is 0 without a keyboard", () => {
    expect(keyboardInset(740, { height: 740, offsetTop: 0 })).toBe(0);
  });

  it("is the height the iOS keyboard takes from the visual viewport", () => {
    // iOS keeps innerHeight; only the visual viewport shrinks.
    expect(keyboardInset(740, { height: 404, offsetTop: 0 })).toBe(336);
  });

  it("leaves out what the visual viewport is scrolled down", () => {
    // Visible: layout px 120 to 524; the sheet's bottom belongs at 524.
    expect(keyboardInset(740, { height: 404, offsetTop: 120 })).toBe(216);
  });

  it("is 0 where the layout viewport shrinks with the keyboard", () => {
    // Chrome on Android, interactive-widget=resizes-content.
    expect(keyboardInset(404, { height: 404, offsetTop: 0 })).toBe(0);
  });

  it("is never negative", () => {
    expect(keyboardInset(740, { height: 740.5, offsetTop: 2 })).toBe(0);
  });
});
