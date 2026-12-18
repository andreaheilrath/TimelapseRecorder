import { Activity, Camera, Film, Settings } from "lucide-react";
import { BELOW_STATUS } from "@/shared/paths";

export const TABS = [
  { to: "/", label: "Status", Icon: Activity },
  { to: "/szenen", label: "Szenen", Icon: Film },
  { to: "/recorder", label: "Recorder", Icon: Camera },
  { to: "/system", label: "System", Icon: Settings },
];

/**
 * Where the header's back button leads from a page below a tab, e.g.
 * from a scene to Szenen; none on a tab itself.
 */
export function backOf(pathname: string): { to: string; label: string } | null {
  if (BELOW_STATUS.includes(pathname)) return { to: "/", label: "Status" };
  const parts = pathname.split("/").filter(Boolean);
  if (parts.length < 2) return null;
  const to = `/${parts.slice(0, -1).join("/")}`;
  const tab = TABS.find((candidate) => candidate.to === to);
  return tab ? { to, label: tab.label } : null;
}
