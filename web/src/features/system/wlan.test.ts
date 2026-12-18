import { describe, expect, it } from "vitest";
import type { WlanInfo } from "@/shared/api/generated";
import { wlanMode } from "./wlan";

describe("wlan mode", () => {
  it.each<[WlanInfo, string]>([
    [
      { mode: "client", ssid: "Atelier", automatic: null, join: null },
      "Client",
    ],
    [
      { mode: "hotspot", ssid: "Zeitmaschine", automatic: null, join: null },
      "Hotspot",
    ],
    [
      {
        mode: "hotspot",
        ssid: "Zeitmaschine",
        automatic: "no_network",
        join: null,
      },
      "Hotspot (automatisch, kein bekanntes WLAN gefunden)",
    ],
    [
      {
        mode: "hotspot",
        ssid: "Zeitmaschine",
        automatic: "not_connected",
        join: null,
      },
      "Hotspot (automatisch, WLAN nicht erreichbar)",
    ],
    [{ mode: "unknown", ssid: null, automatic: null, join: null }, "unbekannt"],
  ])("%o reads %s", (wlan, text) => {
    expect(wlanMode(wlan)).toBe(text);
  });
});
