import { describe, expect, it } from "vitest";
import { pageEnter } from "./tokens";

describe("pageEnter", () => {
  it.each([
    ["/szenen", "/szenen/garten", "push"],
    ["/system", "/system/player", "push"],
    ["/szenen/garten", "/szenen", "pop"],
    ["/system/player", "/system", "pop"],
    // The guide is below Status, though its path has no Status part.
    ["/", "/anleitung", "push"],
    ["/anleitung", "/", "pop"],
    ["/anleitung", "/szenen", "fade"],
    ["/szenen", "/anleitung", "fade"],
    // Status is the root: every tab is "below" it, yet a tab, not deeper.
    ["/", "/szenen", "fade"],
    ["/szenen", "/", "fade"],
    ["/szenen", "/system", "fade"],
    ["/szenen/garten", "/system", "fade"],
    ["/szenen/garten", "/szenen/wiese", "fade"],
    // A prefix of the name is not a parent.
    ["/szene", "/szenen/garten", "fade"],
  ])("%s → %s: %s", (from, to, enter) => {
    expect(pageEnter(from, to)).toBe(enter);
  });
});
