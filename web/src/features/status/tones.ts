import type { Tone } from "./format";

/** Background and text colour per tone, for badges and notices. */
export const TONES: Record<Tone, string> = {
  ok: "bg-ok/15 text-ok",
  warn: "bg-primary/15 text-primary",
  bad: "bg-destructive/15 text-destructive",
  neutral: "bg-muted text-muted-foreground",
};
