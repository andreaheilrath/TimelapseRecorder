import type { DragEndEvent } from "@dnd-kit/react";
import { DragDropProvider, useDragDropManager } from "@dnd-kit/react";
import { isSortable, useSortable } from "@dnd-kit/react/sortable";
import { cn } from "cn";
import { ArrowUpDown, Check, ChevronRight, GripVertical } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { RecordingCard } from "@/features/recording/RecordingCard";
import { type SceneSummary, useListScenesQuery } from "@/shared/api/generated";
import { Appear } from "@/shared/motion/Appear";
import { PLUGINS, SENSORS } from "./dragging";
import { Thumb } from "./Thumb";
import { TrashSection } from "./TrashSection";
import { dropMove, listSignature, sceneFacts } from "./format";
import { useMoveScene } from "./useMoveScene";

/**
 * The scenes in the display's order. The recording card holds the live
 * slot at the top (L1): it stands for the live scene and its controls.
 */
export function ScenesPage() {
  return (
    <div className="space-y-2">
      <Appear index={0}>
        <RecordingCard />
      </Appear>
      <SceneList />
    </div>
  );
}

function SceneList() {
  const { data: scenes, isError } = useListScenesQuery();
  if (!scenes) {
    return (
      <p className="py-4 text-muted-foreground">
        {isError ? "Szenen nicht erreichbar." : "Lade Szenen …"}
      </p>
    );
  }
  const trash = (
    <TrashSection sceneIds={scenes.map((scene) => scene.id).join("/")} />
  );
  if (scenes.length === 0) {
    return (
      <>
        <p className="py-4 text-muted-foreground">Noch keine Szenen.</p>
        {trash}
      </>
    );
  }
  return (
    <>
      {/* A live scene alone is all in the card above. */}
      {!scenes.every((scene) => scene.live) && (
        <SortableScenes scenes={scenes} />
      )}
      {trash}
    </>
  );
}

/**
 * The scenes after the live slot in the order the display shows them.
 * Each card links to its scene, with an arrow as the recording card has;
 * „Reihenfolge ändern“ turns the arrows into handles, and the cards are
 * then reordered by dragging a handle, not opened. A drop sends the whole
 * list, live and hidden scenes included; the list shows the new order at
 * once and the event stream confirms it.
 */
function SortableScenes({ scenes }: { scenes: SceneSummary[] }) {
  const { move, moving } = useMoveScene(scenes);
  const [sorting, setSorting] = useState(false);
  // L1: the live scene is first and not sortable; the recording card shows
  // it, and the sortables count from the scene after it.
  const first = scenes[0].live ? 1 : 0;
  // One scene alone has no order to change.
  const sortable = scenes.length - first > 1;

  function drop({ canceled, operation: { source } }: DragEndEvent) {
    if (canceled || !isSortable(source)) return;
    const step = dropMove(scenes, String(source.id), source.index);
    if (step) void move(step.from, step.to);
  }

  return (
    <DragDropProvider sensors={SENSORS} plugins={PLUGINS} onDragEnd={drop}>
      <CancelOnChange signature={listSignature(scenes)} />
      {sortable && (
        <div className="flex justify-end">
          <Button
            type="button"
            variant={sorting ? "default" : "ghost"}
            size="sm"
            aria-pressed={sorting}
            onClick={() => setSorting(!sorting)}
          >
            {sorting ? <Check aria-hidden /> : <ArrowUpDown aria-hidden />}
            {sorting ? "Fertig" : "Reihenfolge ändern"}
          </Button>
        </div>
      )}
      <ul className="space-y-2">
        {scenes.map((scene, index) =>
          scene.live ? null : sorting && sortable ? (
            <SortableScene
              key={scene.id}
              scene={scene}
              index={index - first}
              first={first}
              disabled={moving}
            />
          ) : (
            // Not sortable while the cards are links: dnd-kit would make
            // each item a button and drag the whole card.
            <li key={scene.id}>
              <Appear index={index - first + 1}>
                <SceneCard scene={scene} handle={null} />
              </Appear>
            </li>
          ),
        )}
      </ul>
    </DragDropProvider>
  );
}

/**
 * Cancels a drag when the list changes under it, e.g. a recording started
 * on another phone: dnd-kit puts the cards back, and nothing is sent for
 * a list the user did not see.
 */
function CancelOnChange({ signature }: { signature: string }) {
  const manager = useDragDropManager();
  useEffect(() => {
    if (manager && !manager.dragOperation.status.idle) {
      manager.actions.stop({ canceled: true });
    }
  }, [manager, signature]);
  return null;
}

function SortableScene({
  scene,
  index,
  first,
  disabled,
}: {
  scene: SceneSummary;
  index: number;
  /** Where the sortables start in the whole list, for the announcements. */
  first: number;
  disabled: boolean;
}) {
  const { ref, handleRef, isDragging } = useSortable({
    id: scene.id,
    index,
    disabled,
    data: { title: scene.title, first },
  });
  return (
    <li ref={ref} className={cn(isDragging && "relative z-10 shadow-lg")}>
      {/* Inside the item: dnd-kit moves the item itself while dragging. */}
      <Appear index={index + 1}>
        <SceneCard
          scene={scene}
          handle={
            <Button
              ref={handleRef}
              type="button"
              variant="ghost"
              size="icon"
              aria-label={`„${scene.title}“ verschieben`}
              aria-roledescription="Ziehgriff"
              aria-disabled={disabled}
              // Only the handle keeps the browser from scrolling, so a drag
              // starts at once; the rest of the card scrolls the list.
              className="cursor-grab touch-none aria-disabled:opacity-50"
            >
              <GripVertical />
            </Button>
          }
        />
      </Appear>
    </li>
  );
}

const CARD = "rounded-xl bg-card p-2 ring-1 ring-foreground/10";
const ROW = "flex min-h-11 items-center gap-3";

/**
 * A link to the scene's page with an arrow, as the recording card is; while
 * the order is changed, the card with the drag handle instead, no link.
 */
function SceneCard({
  scene,
  handle,
}: {
  scene: SceneSummary;
  handle: ReactNode;
}) {
  const body = (
    <>
      <Thumb scene={scene} />
      <span className="min-w-0 flex-1 space-y-1">
        <span className="block truncate font-heading">{scene.title}</span>
        <span className="block font-mono text-xs text-muted-foreground">
          {sceneFacts(scene)}
        </span>
        {scene.hidden && (
          <span className="flex gap-1">
            <Badge variant="secondary">ausgeblendet</Badge>
          </span>
        )}
      </span>
    </>
  );
  if (handle) {
    return (
      <div className={cn(CARD, ROW)}>
        {body}
        {handle}
      </div>
    );
  }
  return (
    <Link
      to={`/szenen/${encodeURIComponent(scene.id)}`}
      className={cn(
        CARD,
        ROW,
        "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
      )}
    >
      {body}
      <ChevronRight
        aria-hidden
        className="size-5 shrink-0 text-muted-foreground"
      />
    </Link>
  );
}
