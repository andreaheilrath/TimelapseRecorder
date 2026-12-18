import type { WlanJoin } from "@/shared/api/generated";
import type { Tone } from "@/features/status/format";

// As zeitmaschine-wlan join and the server take them (WPA's limits).
const SSID_BYTES = 32;
const PSK_MIN = 8;
const PSK_MAX = 63;

/** The hotspot's name, fixed in deploy/zeitmaschine-wlan. */
export const HOTSPOT_SSID = "Zeitmaschine";

/** Why the Pi cannot join a network of this name; null if it can. */
export function ssidProblem(ssid: string): string | null {
  const bytes = new TextEncoder().encode(ssid).length;
  // No control characters: below U+0020, and U+007F.
  const control = [...ssid].some((char) => {
    const code = char.charCodeAt(0);
    return code < 0x20 || code === 0x7f;
  });
  if (bytes >= 1 && bytes <= SSID_BYTES && !control) return null;
  return `Der WLAN-Name muss 1 bis ${SSID_BYTES} Bytes lang sein, ohne Steuerzeichen.`;
}

/** Why this cannot be a WPA password; null if it can. Empty: open WLAN. */
export function passwordProblem(password: string): string | null {
  if (
    password === "" ||
    (password.length >= PSK_MIN &&
      password.length <= PSK_MAX &&
      /^[ -~]*$/.test(password))
  ) {
    return null;
  }
  return `Das Passwort muss ${PSK_MIN} bis ${PSK_MAX} Zeichen lang sein, ohne Umlaute; leer für ein offenes WLAN.`;
}

const REASONS: Record<NonNullable<WlanJoin["reason"]>, string> = {
  wrong_password: "Das Passwort stimmt wohl nicht.",
  not_found: "Das WLAN war nicht zu finden.",
  timeout: "In 45 Sekunden kam keine Verbindung zustande.",
  invalid: "Name oder Passwort waren ungültig.",
  failed: "Die Verbindung kam nicht zustande.",
};

/** How the last join went, as a notice. */
export function joinNotice(join: WlanJoin): { tone: Tone; text: string } {
  const name = `„${join.ssid}“`;
  switch (join.state) {
    case "joining":
      return { tone: "neutral", text: `Wechsel ins WLAN ${name} läuft …` };
    case "connected":
      return { tone: "ok", text: `Im WLAN ${name} verbunden.` };
    case "failed":
      return {
        tone: "bad",
        text: `Der Wechsel ins WLAN ${name} hat nicht geklappt. ${REASONS[join.reason ?? "failed"]} Der Hotspot ist wieder an.`,
      };
  }
}
