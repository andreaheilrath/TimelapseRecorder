import { cn } from "cn";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import type { Label } from "./format";
import { TONES } from "./tones";

// Shared by the status page and the recorder card on the scenes page.

export function StateBadge({ label }: { label: Label }) {
  return (
    <Badge className={cn("h-auto whitespace-normal", TONES[label.tone])}>
      {label.text}
    </Badge>
  );
}

/** One term and its value in a card's `<dl>`. */
export function Row({
  term,
  mono = false,
  children,
}: {
  term: string;
  mono?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="grid grid-cols-[8rem_1fr] gap-2">
      <dt className="text-muted-foreground">{term}</dt>
      <dd className={cn("min-w-0 wrap-anywhere", mono && "font-mono")}>
        {children}
      </dd>
    </div>
  );
}
