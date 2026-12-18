import { Navigate, useParams } from "react-router";
import { useListScenesQuery } from "@/shared/api/generated";
import { DeleteScene } from "./DeleteScene";
import { sceneFacts } from "./format";
import { SceneForm } from "./SceneForm";

/**
 * A scene's page; the live scene's is the Recorder tab. The way back to
 * Szenen is in the header.
 */
export function SceneDetailPage() {
  const { id } = useParams();
  const { scene, isLoading } = useListScenesQuery(undefined, {
    selectFromResult: ({ data, isLoading }) => ({
      scene: data?.find((candidate) => candidate.id === id),
      isLoading,
    }),
  });
  if (scene?.live) return <Navigate to="/recorder" replace />;
  return (
    <section className="space-y-4">
      {scene ? (
        <>
          <header className="space-y-1">
            <h2 className="font-heading text-lg">{scene.title}</h2>
            <p className="font-mono text-xs text-muted-foreground">
              {sceneFacts(scene)}
            </p>
            <p className="font-mono text-xs break-all text-muted-foreground">
              {scene.id}
            </p>
          </header>
          {/* A fresh form per scene; later changes from other phones reach
              the fields not edited here and leave what is being typed
              alone. */}
          <SceneForm key={scene.id} scene={scene} />
          <DeleteScene scene={scene} />
        </>
      ) : (
        <p className="text-muted-foreground">
          {isLoading ? "Lade Szene …" : "Diese Szene gibt es nicht."}
        </p>
      )}
    </section>
  );
}
