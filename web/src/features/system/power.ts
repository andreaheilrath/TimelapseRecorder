import type { Throttled } from "@/shared/api/generated";
import type { Tone } from "@/features/status/format";

export type PowerWarning = {
  title: string;
  advice: string;
  tone: Tone;
  /** alert for under-voltage now, status for one that has passed. */
  role: "alert" | "status";
};

/**
 * Under-voltage now, or since boot: a weak supply makes installs crash and
 * files come out empty. Null without it, or off a Pi. Throttling or heat
 * alone is no power problem: the status page shows it, as the player does.
 */
export function powerWarning(throttled: Throttled | null): PowerWarning | null {
  if (throttled?.under_voltage) {
    return {
      title: "Strom: Unterspannung jetzt!",
      advice:
        "Netzteil oder Kabel ist zu schwach: das offizielle Netzteil und " +
        "ein kurzes, dickes Kabel verwenden.",
      tone: "bad",
      role: "alert",
    };
  }
  if (throttled?.under_voltage_occurred) {
    return {
      title: "Die Stromversorgung war seit dem Start zeitweise zu schwach.",
      advice:
        "Besser das offizielle Netzteil und ein kurzes, dickes Kabel " +
        "verwenden; nach einem Neustart verschwindet der Hinweis.",
      tone: "warn",
      role: "status",
    };
  }
  return null;
}
