import { toast } from "sonner";
import { failureText } from "@/features/recording/errors";
import { RecordingPanel } from "@/features/recording/RecordingPanel";
import { useSetPlayerMutation } from "@/shared/api/enhanced";
import { useGetPlayerQuery } from "@/shared/api/generated";
import { Appear } from "@/shared/motion/Appear";
import { useFrameRotation } from "@/shared/rotation";
import { LivePicture } from "./LivePicture";

/**
 * The recorder: the live picture for aiming the camera and turning it
 * upright, the recording as it runs with everything that can be done
 * with it, or a new one.
 */
export function RecorderPage() {
  const { data: player } = useGetPlayerQuery();
  const [setPlayer] = useSetPlayerMutation();
  const turn = useFrameRotation();
  return (
    <div className="space-y-4">
      <Appear index={0}>
        <LivePicture
          turn={turn ?? 0}
          onTurn={
            player &&
            ((frame_rotation) => {
              setPlayer({ player: { ...player, frame_rotation } })
                .unwrap()
                .catch((error: unknown) => toast.error(failureText(error)));
            })
          }
        />
      </Appear>
      <Appear index={1}>
        <RecordingPanel />
      </Appear>
    </div>
  );
}
