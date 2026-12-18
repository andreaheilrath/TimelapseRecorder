import type { LucideIcon } from "lucide-react";
import type { FormEvent, ReactNode } from "react";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { useKeyboardInset } from "@/shared/keyboard";
import {
  CHOICES,
  type IntervalInput,
  type Unit,
  choiceLabel,
  fromSeconds,
  toSeconds,
} from "./interval";

const UNIT_NAMES: Record<Unit, string> = { s: "Sekunden", min: "Minuten" };

// As the server takes it (scene edit, new recording, ending).
const DESCRIPTION_MAX = 300;

/** A form in a sheet from the bottom, where a thumb reaches it. */
export function FormSheet({
  trigger,
  title,
  description,
  submitLabel,
  submitIcon: SubmitIcon,
  submitVariant = "default",
  cancelLabel,
  busy,
  open,
  onOpenChange,
  onSubmit,
  children,
}: {
  trigger: ReactNode;
  title: string;
  description: ReactNode;
  submitLabel: string;
  submitIcon: LucideIcon;
  submitVariant?: "default" | "destructive";
  /** A second button that closes the sheet without sending. */
  cancelLabel?: string;
  busy: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: () => void;
  children: ReactNode;
}) {
  const keyboard = useKeyboardInset();
  function submit(event: FormEvent) {
    event.preventDefault();
    // Sent once: a second tap or Enter while the first is under way.
    if (busy) return;
    onSubmit();
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetTrigger asChild>{trigger}</SheetTrigger>
      <SheetContent
        side="bottom"
        ref={keyboard}
        // The sheet itself, not the first field: on a phone a focused field
        // brings up the keyboard, which should wait for a tap. A screen
        // reader still reads the sheet's title and description.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement).focus();
        }}
        className="mx-auto max-w-xl rounded-t-xl outline-none"
        // Above the keyboard and no taller than what it leaves; the safe
        // area at the bottom is under the keyboard while that is up.
        // Without the variables: the bottom, 90dvh, the safe area.
        style={{
          bottom: "var(--keyboard-inset, 0px)",
          maxHeight: "min(90dvh, var(--visual-height, 100dvh) - 1rem)",
          paddingBottom:
            "max(0px, env(safe-area-inset-bottom) - var(--keyboard-inset, 0px))",
        }}
      >
        <form
          onSubmit={submit}
          noValidate
          className="flex min-h-0 flex-1 flex-col"
        >
          {/* Only this part scrolls; the buttons stay in reach. */}
          <div className="min-h-0 overflow-y-auto">
            <SheetHeader>
              <SheetTitle>{title}</SheetTitle>
              <SheetDescription>{description}</SheetDescription>
            </SheetHeader>
            <div className="space-y-4 px-4">{children}</div>
          </div>
          <SheetFooter className="shrink-0">
            {/* aria-disabled, not disabled: the button keeps the focus
                while busy and after the server refused. */}
            <Button type="submit" variant={submitVariant} aria-disabled={busy}>
              <SubmitIcon data-icon="inline-start" />
              {submitLabel}
            </Button>
            {cancelLabel !== undefined && (
              <SheetClose asChild>
                <Button type="button" variant="outline">
                  {cancelLabel}
                </Button>
              </SheetClose>
            )}
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

/** The server's text under a field; the field names it by `id`. */
export function FieldError({ id, text }: { id: string; text?: string }) {
  if (text === undefined) return null;
  return (
    <p id={id} className="text-sm text-destructive">
      {text}
    </p>
  );
}

export function TitleField({
  value,
  onChange,
  error,
  required = false,
}: {
  value: string;
  onChange: (value: string) => void;
  error?: string;
  /** Marks the field; the server alone refuses an empty title. */
  required?: boolean;
}) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>Titel</Label>
      <Input
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        maxLength={80}
        // Not a credential, so iOS has less reason for its AutoFill bar.
        name="scene-title"
        autoComplete="off"
        enterKeyHint="done"
        required={required}
        aria-invalid={error !== undefined}
        aria-describedby={error === undefined ? undefined : `${id}-error`}
      />
      <FieldError id={`${id}-error`} text={error} />
    </div>
  );
}

export function DescriptionField({
  value,
  onChange,
  error,
}: {
  value: string;
  onChange: (value: string) => void;
  error?: string;
}) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>Beschreibung</Label>
      <Textarea
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        maxLength={DESCRIPTION_MAX}
        name="scene-description"
        autoComplete="off"
        aria-invalid={error !== undefined}
        aria-describedby={error === undefined ? undefined : `${id}-error`}
      />
      <FieldError id={`${id}-error`} text={error} />
    </div>
  );
}

/**
 * Chips for the usual intervals; "Eigenes" opens a free amount in seconds
 * or minutes. An interval not among the chips starts there.
 */
export function IntervalField({
  value,
  onChange,
  error,
}: {
  value: IntervalInput;
  onChange: (value: IntervalInput) => void;
  error?: string;
}) {
  const id = useId();
  const [custom, setCustom] = useState(
    () => !CHOICES.includes(toSeconds(value)),
  );
  const errorId = error === undefined ? undefined : `${id}-error`;
  return (
    <div className="space-y-2">
      <span
        id={`${id}-label`}
        className="block text-sm leading-none font-medium"
      >
        Intervall
      </span>
      <div
        role="group"
        aria-labelledby={`${id}-label`}
        aria-describedby={custom ? undefined : errorId}
        className="grid grid-cols-5 gap-2"
      >
        {CHOICES.map((seconds) => {
          const chosen = !custom && toSeconds(value) === seconds;
          return (
            <Button
              key={seconds}
              type="button"
              variant={chosen ? "default" : "outline"}
              aria-pressed={chosen}
              className="px-1"
              onClick={() => {
                setCustom(false);
                onChange(fromSeconds(seconds));
              }}
            >
              {choiceLabel(seconds)}
            </Button>
          );
        })}
        <Button
          type="button"
          variant={custom ? "default" : "outline"}
          aria-pressed={custom}
          className="px-1"
          onClick={() => setCustom(true)}
        >
          Eigenes
        </Button>
      </div>
      {custom && (
        <div className="flex gap-2">
          <Input
            id={id}
            value={value.amount}
            onChange={(event) =>
              onChange({ ...value, amount: event.target.value })
            }
            inputMode="decimal"
            name="interval-amount"
            autoComplete="off"
            enterKeyHint="done"
            className="font-mono"
            aria-label="Eigenes Intervall"
            aria-invalid={error !== undefined}
            aria-describedby={errorId}
          />
          {(Object.keys(UNIT_NAMES) as Unit[]).map((unit) => (
            <Button
              key={unit}
              type="button"
              variant={value.unit === unit ? "default" : "outline"}
              aria-pressed={value.unit === unit}
              aria-label={UNIT_NAMES[unit]}
              className="w-14"
              onClick={() => onChange({ ...value, unit })}
            >
              {unit}
            </Button>
          ))}
        </div>
      )}
      <FieldError id={`${id}-error`} text={error} />
    </div>
  );
}
