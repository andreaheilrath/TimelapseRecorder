import { describe, expect, it } from "vitest";
import { makeStatus } from "@/test/status";
import {
  forecastText,
  formatAge,
  formatFree,
  formatTemperature,
  playerLabel,
  recorderLabel,
  throttleNote,
  throttleWarning,
} from "./format";

const NO_THROTTLE = {
  under_voltage: false,
  freq_capped: false,
  throttled: false,
  soft_temp_limit: false,
  under_voltage_occurred: false,
  freq_capped_occurred: false,
  throttled_occurred: false,
  soft_temp_limit_occurred: false,
};

describe("status formatting", () => {
  it.each([
    // Stopped while paused: the recorder's file still says paused.
    ["paused", true],
    ["paused", false],
    ["recording", false],
  ])(
    "state %s, paused %s, no live scene reads Keine Aufnahme",
    (state, paused) => {
      const { recorder } = makeStatus({
        state,
        paused,
        live_scene_id: null,
        live_scene_title: null,
      });
      expect(recorderLabel(recorder).text).toBe("Keine Aufnahme");
    },
  );

  it.each([
    [0.4, "vor 0 s"],
    [12.9, "vor 12 s"],
    [59.9, "vor 59 s"],
    [60, "vor 1 min"],
    [3599, "vor 59 min"],
    [3600, "vor 1 h"],
    [86399, "vor 23 h"],
    [86400, "vor 1 Tag"],
    [3 * 86400, "vor 3 Tagen"],
  ])("an age of %s s reads %s", (seconds, text) => {
    expect(formatAge(seconds)).toBe(text);
  });

  it.each([
    [makeStatus({}, { forecast_days: 4.9 }), "reicht noch für 4 Tage"],
    [makeStatus({}, { forecast_days: 1.5 }), "reicht noch für 1 Tag"],
    [makeStatus({}, { forecast_days: 0.25 }), "reicht noch für 6 h"],
    [makeStatus({}, { forecast_days: 0 }), "Speicher reicht nicht mehr"],
    [
      makeStatus({ live_scene_id: null }, { forecast_days: null }),
      "Keine Prognose ohne Live-Szene",
    ],
    [
      makeStatus({}, { forecast_days: null, free_mb: null }),
      "Keine Prognose: freier Speicher unbekannt",
    ],
    [
      makeStatus({}, { forecast_days: null }),
      "Keine Prognose: noch zu wenige Bilder",
    ],
  ])("forecast %#: %s", (status, text) => {
    expect(forecastText(status)).toBe(text);
  });

  it("free space is in decimal gigabytes with a comma", () => {
    expect(formatFree(12000)).toBe("12,6 GB");
  });

  it("temperature has one decimal with a comma", () => {
    expect(formatTemperature(52.34)).toBe("52,3 °C");
  });

  it.each([
    [null, null, null],
    [NO_THROTTLE, null, null],
    [
      { ...NO_THROTTLE, under_voltage_occurred: true },
      null,
      "Seit dem Start aufgetreten: Unterspannung",
    ],
    [{ ...NO_THROTTLE, under_voltage: true }, "Unterspannung", null],
    [
      { ...NO_THROTTLE, freq_capped: true, soft_temp_limit: true },
      "Takt begrenzt, Temperaturlimit",
      null,
    ],
    [
      { ...NO_THROTTLE, throttled_occurred: true, freq_capped_occurred: true },
      null,
      "Seit dem Start aufgetreten: Takt begrenzt, gedrosselt",
    ],
  ])(
    "current throttle flags warn, past ones note (%#)",
    (throttled, warning, note) => {
      expect(throttleWarning(throttled)).toBe(warning);
      expect(throttleNote(throttled)).toBe(note);
    },
  );

  it.each([
    [3, "Player läuft", "ok"],
    [30, "Player läuft", "ok"],
    [31, "Player antwortet nicht (zuletzt vor 31 s)", "bad"],
    [null, "Player antwortet nicht", "bad"],
  ])("a heartbeat %s s old reads %s", (age, text, tone) => {
    expect(playerLabel(age)).toEqual({ text, tone });
  });
});
