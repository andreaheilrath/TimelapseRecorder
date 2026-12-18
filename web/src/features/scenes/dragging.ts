import { Accessibility, PointerActivationConstraints } from "@dnd-kit/dom";
import type { Draggable } from "@dnd-kit/dom";
import {
  type DragEndEvent,
  DragDropProvider,
  type DragOverEvent,
  type DragStartEvent,
  KeyboardSensor,
  PointerSensor,
} from "@dnd-kit/react";
import { isSortable } from "@dnd-kit/react/sortable";
import type { ComponentProps } from "react";

type Plugins = NonNullable<ComponentProps<typeof DragDropProvider>["plugins"]>;

// How the scene list is dragged; module constants, so the provider gets
// the same objects on every render.

export const SENSORS = [
  PointerSensor.configure({
    // The handle lifts at once: a finger on it does not scroll (it has
    // touch-action none), so no delay is needed to tell the two apart. A
    // few pixels keep a plain tap or click from lifting it.
    activationConstraints: (event) => [
      new PointerActivationConstraints.Distance({
        value: event.pointerType === "touch" ? 3 : 5,
      }),
    ],
  }),
  // Space or Enter on the focused handle lifts it, arrows move, Space
  // drops, Escape cancels.
  KeyboardSensor,
];

function title(source: Draggable | null): string {
  return `„${source?.data?.title ?? ""}“`;
}

/**
 * Where the dragged scene would land, counted in the whole list as the
 * user sees it: below a live scene the first sortable is place 2. The
 * card takes the place of the one it is over.
 */
function place({ operation: { source, target } }: DragOverEvent) {
  if (!isSortable(target) || target.id === source?.id) return undefined;
  const first = Number(source?.data?.first ?? 0);
  return `${title(source)} an Stelle ${first + target.index + 1}.`;
}

/** dnd-kit's screen reader texts, in German. */
const GERMAN = Accessibility.configure({
  screenReaderInstructions: {
    draggable:
      "Leertaste hebt die Szene an. Pfeiltasten verschieben sie, Leertaste legt sie ab, Escape bricht ab.",
  },
  announcements: {
    dragstart: ({ operation }: DragStartEvent) =>
      `${title(operation.source)} angehoben.`,
    dragover: place,
    dragend: ({ operation, canceled }: DragEndEvent) =>
      canceled
        ? `Verschieben von ${title(operation.source)} abgebrochen.`
        : `${title(operation.source)} abgelegt.`,
  },
});

/** The default plugins, with the accessibility one speaking German. */
export const PLUGINS: Plugins = (defaults) =>
  defaults.map((plugin) => (plugin === Accessibility ? GERMAN : plugin));
