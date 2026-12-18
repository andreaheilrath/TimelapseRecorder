import { describe, expect, it } from "vitest";
import { formatInterval, fromSeconds, toSeconds } from "./interval";

describe("interval", () => {
  it.each([
    [{ amount: "30", unit: "s" }, 30],
    [{ amount: " 1,5 ", unit: "min" }, 90],
    [{ amount: "0.5", unit: "s" }, 0.5],
    [{ amount: "", unit: "s" }, 0],
    [{ amount: "zehn", unit: "s" }, NaN],
  ] as const)("%o is %d s", (input, seconds) => {
    expect(toSeconds(input)).toBe(seconds);
  });

  it.each([
    [10, "10 s"],
    [60, "60 s"],
    [90, "90 s"],
    [300, "5 min"],
    [1.5, "1,5 s"],
  ])("%d s reads %s and returns as typed", (seconds, text) => {
    expect(formatInterval(seconds)).toBe(text);
    expect(toSeconds(fromSeconds(seconds))).toBe(seconds);
  });
});
