import { cn } from "cn";
import { ChevronRight } from "lucide-react";
import type { ComponentType, ReactNode } from "react";
import { Link } from "react-router";
import { TONES } from "@/features/status/tones";

/**
 * The way to a page below a tab, with what it is for and, where there is
 * something to know before opening it, a notice.
 */
export function PageRow({
  to,
  icon: Icon,
  title,
  description,
  notice,
}: {
  to: string;
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  title: string;
  description?: string;
  notice?: ReactNode;
}) {
  return (
    <Link
      to={to}
      className="flex min-h-11 items-center gap-3 rounded-xl bg-card p-4 text-sm ring-1 ring-foreground/10 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <Icon className="size-5 shrink-0 text-primary" aria-hidden />
      <span className="min-w-0 flex-1 space-y-1">
        <span className="block font-heading text-base">{title}</span>
        {description && (
          <span className="block text-muted-foreground">{description}</span>
        )}
        {notice}
      </span>
      <ChevronRight
        className="size-5 shrink-0 text-muted-foreground"
        aria-hidden
      />
    </Link>
  );
}

export function RowNotice({
  tone,
  text,
}: {
  tone: keyof typeof TONES;
  text: string;
}) {
  return (
    <span className={cn("block rounded-md px-2 py-1 text-xs", TONES[tone])}>
      {text}
    </span>
  );
}
