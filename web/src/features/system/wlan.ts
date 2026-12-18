import type { WlanInfo } from "@/shared/api/generated";

const MODES: Record<WlanInfo["mode"], string> = {
  hotspot: "Hotspot",
  client: "Client",
  unknown: "unbekannt",
};

const REASONS: Record<NonNullable<WlanInfo["automatic"]>, string> = {
  no_network: "kein bekanntes WLAN gefunden",
  not_connected: "WLAN nicht erreichbar",
};

/**
 * The WLAN mode as the service mode's WLAN view words it; a hotspot that
 * came up by itself at boot says so, and why.
 */
export function wlanMode(wlan: WlanInfo): string {
  const mode = MODES[wlan.mode];
  return wlan.automatic
    ? `${mode} (automatisch, ${REASONS[wlan.automatic]})`
    : mode;
}
