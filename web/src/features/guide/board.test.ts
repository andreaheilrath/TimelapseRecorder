import { describe, expect, it } from "vitest";
import {
  HEADER,
  HEADER_NAMES,
  PARTS,
  PORTRAIT,
  headerPins,
  pinOf,
} from "./board";

describe("board geometry", () => {
  const pins = headerPins([]);
  const pin = (n: number) => pins.find((p) => p.pin === n)!;

  it("draws pin 1 top left and pin 2 top right, on the board and in the diagram", () => {
    const top = Math.min(...pins.map((p) => p.y));
    expect(pin(1).y).toBe(top);
    expect(pin(2).y).toBe(top);
    expect(pin(1).x).toBeLessThan(pin(2).x);
    expect([pin(1).row, pin(1).column]).toEqual([0, 0]);
    expect([pin(2).row, pin(2).column]).toEqual([0, 1]);
    expect([pin(40).row, pin(40).column]).toEqual([19, 1]);
  });

  it("puts the header on the right edge, away from the USB end", () => {
    expect(HEADER.x + HEADER.width).toBeGreaterThan(PORTRAIT.width - 4);
    expect(pin(1).y).toBeLessThan(pin(39).y);
    // The edge row holds the even pins.
    expect(pin(2).x).toBeGreaterThan(pin(1).x);
    expect(pin(2).x).toBeLessThan(PORTRAIT.width);
  });

  it("puts LAN and USB at the bottom, USB-C, HDMI and audio on the left", () => {
    const part = (label: string) => PARTS.find((p) => p.label === label)!.box;
    // Turned frame: y down from the top, x right from the left edge.
    for (const label of ["LAN", "USB 3", "USB 2"]) {
      const box = part(label);
      expect(box.y + box.height).toBeGreaterThanOrEqual(PORTRAIT.height);
      expect(box.y).toBeGreaterThan(PORTRAIT.height / 2);
    }
    for (const label of ["Strom USB-C", "HDMI 0", "HDMI 1", "Audio"]) {
      const box = part(label);
      expect(box.x).toBeLessThanOrEqual(0);
      expect(box.x + box.width).toBeLessThan(PORTRAIT.width / 2);
    }
  });

  it("names the pins as gpiozero does", () => {
    expect(HEADER_NAMES).toHaveLength(40);
    expect(pin(1).kind).toBe("3v3");
    expect(pin(2).kind).toBe("5v");
    expect(pins.filter((p) => p.kind === "gnd").map((p) => p.pin)).toEqual([
      6, 9, 14, 20, 25, 30, 34, 39,
    ]);
    expect([pinOf(2), pinOf(27), pinOf(18), pinOf(40)]).toEqual([
      3,
      13,
      12,
      undefined,
    ]);
  });
});
