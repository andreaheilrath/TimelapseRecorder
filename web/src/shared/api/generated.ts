import { baseApi as api } from "./baseApi";
const injectedRtkApi = api.injectEndpoints({
  endpoints: (build) => ({
    getStatus: build.query<GetStatusApiResponse, GetStatusApiArg>({
      query: () => ({ url: `/api/status` }),
    }),
    startRecording: build.mutation<
      StartRecordingApiResponse,
      StartRecordingApiArg
    >({
      query: (queryArg) => ({
        url: `/api/recording`,
        method: "POST",
        body: queryArg.newRecording,
      }),
    }),
    changeInterval: build.mutation<
      ChangeIntervalApiResponse,
      ChangeIntervalApiArg
    >({
      query: (queryArg) => ({
        url: `/api/recording`,
        method: "PATCH",
        body: queryArg.intervalChange,
      }),
    }),
    stopRecording: build.mutation<
      StopRecordingApiResponse,
      StopRecordingApiArg
    >({
      query: (queryArg) => ({
        url: `/api/recording/stop`,
        method: "POST",
        body: queryArg.body,
      }),
    }),
    pauseRecording: build.mutation<
      PauseRecordingApiResponse,
      PauseRecordingApiArg
    >({
      query: () => ({ url: `/api/recording/pause`, method: "POST" }),
    }),
    resumeRecording: build.mutation<
      ResumeRecordingApiResponse,
      ResumeRecordingApiArg
    >({
      query: () => ({ url: `/api/recording/resume`, method: "POST" }),
    }),
    listScenes: build.query<ListScenesApiResponse, ListScenesApiArg>({
      query: () => ({ url: `/api/scenes` }),
    }),
    orderScenes: build.mutation<OrderScenesApiResponse, OrderScenesApiArg>({
      query: (queryArg) => ({
        url: `/api/scenes/order`,
        method: "PUT",
        body: queryArg.sceneOrder,
      }),
    }),
    changeScene: build.mutation<ChangeSceneApiResponse, ChangeSceneApiArg>({
      query: (queryArg) => ({
        url: `/api/scenes/${queryArg.sceneId}`,
        method: "PATCH",
        body: queryArg.sceneChange,
      }),
    }),
    deleteScene: build.mutation<DeleteSceneApiResponse, DeleteSceneApiArg>({
      query: (queryArg) => ({
        url: `/api/scenes/${queryArg.sceneId}`,
        method: "DELETE",
      }),
    }),
    listTrash: build.query<ListTrashApiResponse, ListTrashApiArg>({
      query: () => ({ url: `/api/trash` }),
    }),
    emptyTrash: build.mutation<EmptyTrashApiResponse, EmptyTrashApiArg>({
      query: (queryArg) => ({
        url: `/api/trash`,
        method: "DELETE",
        body: queryArg.trashIds,
      }),
    }),
    restoreScene: build.mutation<RestoreSceneApiResponse, RestoreSceneApiArg>({
      query: (queryArg) => ({
        url: `/api/trash/${queryArg.trashId}/restore`,
        method: "POST",
      }),
    }),
    purgeScene: build.mutation<PurgeSceneApiResponse, PurgeSceneApiArg>({
      query: (queryArg) => ({
        url: `/api/trash/${queryArg.trashId}`,
        method: "DELETE",
      }),
    }),
    requestPreview: build.mutation<
      RequestPreviewApiResponse,
      RequestPreviewApiArg
    >({
      query: () => ({ url: `/api/camera/preview`, method: "POST" }),
    }),
    getSystem: build.query<GetSystemApiResponse, GetSystemApiArg>({
      query: () => ({ url: `/api/system` }),
    }),
    shutdown: build.mutation<ShutdownApiResponse, ShutdownApiArg>({
      query: () => ({ url: `/api/system/shutdown`, method: "POST" }),
    }),
    reboot: build.mutation<RebootApiResponse, RebootApiArg>({
      query: () => ({ url: `/api/system/reboot`, method: "POST" }),
    }),
    listWlanNetworks: build.query<
      ListWlanNetworksApiResponse,
      ListWlanNetworksApiArg
    >({
      query: () => ({ url: `/api/system/wlan/networks` }),
    }),
    joinWlan: build.mutation<JoinWlanApiResponse, JoinWlanApiArg>({
      query: (queryArg) => ({
        url: `/api/system/wlan/join`,
        method: "POST",
        body: queryArg.wlanJoinRequest,
      }),
    }),
    setClock: build.mutation<SetClockApiResponse, SetClockApiArg>({
      query: (queryArg) => ({
        url: `/api/system/clock`,
        method: "POST",
        body: queryArg.phoneTime,
      }),
    }),
    getPlayer: build.query<GetPlayerApiResponse, GetPlayerApiArg>({
      query: () => ({ url: `/api/player` }),
    }),
    setPlayer: build.mutation<SetPlayerApiResponse, SetPlayerApiArg>({
      query: (queryArg) => ({
        url: `/api/player`,
        method: "PUT",
        body: queryArg.player,
      }),
    }),
    resetPlayer: build.mutation<ResetPlayerApiResponse, ResetPlayerApiArg>({
      query: () => ({ url: `/api/player`, method: "DELETE" }),
    }),
    getHealth: build.query<GetHealthApiResponse, GetHealthApiArg>({
      query: () => ({ url: `/api/health` }),
    }),
  }),
  overrideExisting: false,
});
export { injectedRtkApi as api };
export type GetStatusApiResponse = /** status 200 Successful Response */ Status;
export type GetStatusApiArg = void;
export type StartRecordingApiResponse =
  /** status 200 Successful Response */ Recording;
export type StartRecordingApiArg = {
  newRecording: NewRecording;
};
export type ChangeIntervalApiResponse =
  /** status 200 Successful Response */ Recording;
export type ChangeIntervalApiArg = {
  intervalChange: IntervalChange;
};
export type StopRecordingApiResponse =
  /** status 200 Successful Response */ Recording;
export type StopRecordingApiArg = {
  body: Ending | null;
};
export type PauseRecordingApiResponse =
  /** status 200 Successful Response */ Recording;
export type PauseRecordingApiArg = void;
export type ResumeRecordingApiResponse =
  /** status 200 Successful Response */ Recording;
export type ResumeRecordingApiArg = void;
export type ListScenesApiResponse =
  /** status 200 Successful Response */ SceneSummary[];
export type ListScenesApiArg = void;
export type OrderScenesApiResponse = unknown;
export type OrderScenesApiArg = {
  sceneOrder: SceneOrder;
};
export type ChangeSceneApiResponse = unknown;
export type ChangeSceneApiArg = {
  sceneId: string;
  sceneChange: SceneChange;
};
export type DeleteSceneApiResponse =
  /** status 200 Successful Response */ TrashedId;
export type DeleteSceneApiArg = {
  sceneId: string;
};
export type ListTrashApiResponse = /** status 200 Successful Response */ Trash;
export type ListTrashApiArg = void;
export type EmptyTrashApiResponse =
  /** status 200 Successful Response */ TrashIds;
export type EmptyTrashApiArg = {
  trashIds: TrashIds;
};
export type RestoreSceneApiResponse =
  /** status 200 Successful Response */ TrashedId;
export type RestoreSceneApiArg = {
  trashId: string;
};
export type PurgeSceneApiResponse = unknown;
export type PurgeSceneApiArg = {
  trashId: string;
};
export type RequestPreviewApiResponse =
  /** status 200 Successful Response */ Preview;
export type RequestPreviewApiArg = void;
export type GetSystemApiResponse =
  /** status 200 Successful Response */ SystemInfo;
export type GetSystemApiArg = void;
export type ShutdownApiResponse = /** status 202 Successful Response */ any;
export type ShutdownApiArg = void;
export type RebootApiResponse = /** status 202 Successful Response */ any;
export type RebootApiArg = void;
export type ListWlanNetworksApiResponse =
  /** status 200 Successful Response */ WlanNetworks;
export type ListWlanNetworksApiArg = void;
export type JoinWlanApiResponse = /** status 202 Successful Response */ any;
export type JoinWlanApiArg = {
  wlanJoinRequest: WlanJoinRequest;
};
export type SetClockApiResponse =
  /** status 200 Successful Response */ ClockAnswer;
export type SetClockApiArg = {
  phoneTime: PhoneTime;
};
export type GetPlayerApiResponse = /** status 200 Successful Response */ Player;
export type GetPlayerApiArg = void;
export type SetPlayerApiResponse = /** status 200 Successful Response */ Player;
export type SetPlayerApiArg = {
  player: Player;
};
export type ResetPlayerApiResponse =
  /** status 200 Successful Response */ Player;
export type ResetPlayerApiArg = void;
export type GetHealthApiResponse = /** status 200 Successful Response */ Health;
export type GetHealthApiArg = void;
export type RecorderStatus = {
  /** recording, paused, no_live_scene, disk_low, disk_error, camera_error, write_error, error or stopped; null without a readable status file or before the recorder's first step. A recorder newer than this may report other values */
  state: string | null;
  /** The status file is readable and was rewritten within the last 180 s; false means the recorder hangs or does not run */
  reporting: boolean;
  live_scene_id: string | null;
  live_scene_title: string | null;
  /** The live scene is paused (L10), from its scene.toml, so also while the recorder does not run; false without one */
  paused: boolean;
  /** The live scene's capture interval, bounded to 1 s … 1 day */
  interval_s: number | null;
  /** Seconds since the last stored frame */
  last_capture_age_s: number | null;
  /** The latest problem, kept after it is resolved */
  last_error: string | null;
  last_error_at: string | null;
  camera_width: number | null;
  camera_height: number | null;
};
export type DiskStatus = {
  /** Free MiB; null if unreadable */
  free_mb: number | null;
  /** The recorder stops capturing below this */
  min_free_mb: number;
  /** Days of recording left at the live scene's rate; null without a live scene, with fewer than 2 frames or with empty frames */
  forecast_days: number | null;
};
export type Throttled = {
  under_voltage: boolean;
  freq_capped: boolean;
  throttled: boolean;
  soft_temp_limit: boolean;
  under_voltage_occurred: boolean;
  freq_capped_occurred: boolean;
  throttled_occurred: boolean;
  soft_temp_limit_occurred: boolean;
};
export type SystemStatus = {
  cpu_temperature_c: number | null;
  throttled: Throttled | null;
  uptime_s: number | null;
  /** Package version and git commit */
  version: string;
};
export type PlayerStatus = {
  /** Seconds since the player's last heartbeat (every 5 s); null without a readable heartbeat */
  heartbeat_age_s: number | null;
};
export type Status = {
  recorder: RecorderStatus;
  disk: DiskStatus;
  system: SystemStatus;
  player: PlayerStatus;
};
export type Recording = {
  id: string;
};
export type ValidationError = {
  loc: (string | number)[];
  msg: string;
  type: string;
  input?: any;
  ctx?: object;
};
export type HttpValidationError = {
  detail?: ValidationError[];
};
export type NewRecording = {
  title: string;
  interval_s: number;
  description?: string | null;
};
export type IntervalChange = {
  interval_s: number;
};
export type Ending = {
  title?: string;
  description?: string | null;
  hidden?: boolean;
  scene?: string | null;
};
export type SceneSummary = {
  /** The folder name (slug) */
  id: string;
  title: string;
  description: string | null;
  /** Position set by the last reordering; the live scene comes first whatever it says (L1) */
  order: number | null;
  live: boolean;
  /** The live scene's newest frame is recent (L6) */
  live_fresh: boolean;
  /** Left out of the player's show (S11) */
  hidden: boolean;
  /** How fast the player shows it (Z1): every tempo-th frame, 30 pictures a second; null for the player's default */
  tempo: number | null;
  frame_count: number;
  /** Recorded time from first to last frame; null without time stamps */
  real_duration_s: number | null;
  first_wall: string | null;
  /** first_wall was taken on a confirmed clock */
  first_wall_confirmed: boolean;
  last_wall: string | null;
  last_wall_confirmed: boolean;
  /** The index column of the frame to show as the thumbnail (the newest); null without frames */
  thumb_index: number | null;
};
export type SceneOrder = {
  ids: string[];
};
export type SceneChange = {
  title?: string;
  description?: string | null;
  hidden?: boolean;
  tempo?: number | null;
};
export type TrashedId = {
  id: string;
};
export type TrashedSceneSummary = {
  /** Its folder name in the trash: the id it had as a scene, with -2, -3, … if the trash held that one already */
  id: string;
  /** The id if scene.toml is unreadable */
  title: string;
  /** scene.toml could be read */
  readable: boolean;
  /** Hidden again once restored (S11) */
  hidden: boolean;
  frame_count: number;
  /** What purging it frees on disk */
  size_bytes: number;
  deleted_at: string;
  first_wall: string | null;
  /** The index of its newest frame, for the thumbnail; null without frames */
  thumb_index: number | null;
};
export type Trash = {
  scenes: TrashedSceneSummary[];
  /** Bytes all of them take on disk */
  size_bytes: number;
};
export type TrashIds = {
  ids: string[];
};
export type Preview = {
  /** preview.jpg exists */
  available: boolean;
  /** Seconds since preview.jpg was written; null without one */
  age_s: number | null;
  /** As in the status; null without a readable status file */
  recorder_state: string | null;
  /** The recorder rewrote its status file within 180 s */
  reporting: boolean;
  /** The recorder has taken up the request and makes previews; false until it next looks, up to about 5 s */
  preview_active: boolean;
  /** Counts the preview pictures; changes with each new one */
  preview_index: number | null;
};
export type ButtonPin = {
  button: "back" | "play" | "forward" | "prev" | "next";
  /** As on the display, e.g. ◀◀ */
  symbol: string;
  /** German name, e.g. Zurück */
  name: string;
  /** BCM GPIO number */
  gpio: number;
  /** Linux key code the overlay sends */
  keycode: number;
  /** True: read from config.txt on this machine; false: no line found there, gpio is the default */
  in_config: boolean;
};
export type WlanJoin = {
  /** The network asked for */
  ssid: string;
  /** joining while the Pi tries it, the hotspot down; failed: not joined, the hotspot is back */
  state: "joining" | "connected" | "failed";
  /** Why it failed; null unless it did */
  reason:
    ("wrong_password" | "not_found" | "timeout" | "invalid" | "failed") | null;
};
export type WlanInfo = {
  /** unknown when NetworkManager cannot be asked */
  mode: "hotspot" | "client" | "unknown";
  /** The hotspot's name or the network joined; null for none */
  ssid: string | null;
  /** Set while a hotspot runs that came up by itself at boot, the stored mode being client: no known network in range (no_network), or one in range but not joined within 60 s (not_connected). For this boot only; null otherwise */
  automatic: ("no_network" | "not_connected") | null;
  /** The last join of a new WLAN this boot; null for none */
  join: WlanJoin | null;
};
export type SystemInfo = {
  /** Package version and git commit */
  version: string;
  host_name: string;
  /** The name to open the interface by, the same in hotspot and client mode: the host name's first label and .local; null without a usable host name */
  local_name: string | null;
  /** IPv4 and IPv6 addresses for a phone's browser, for when the .local name does not resolve; without loopback and link-local */
  addresses: string[];
  /** The five arcade buttons in machine order, with the GPIO config.txt names for each */
  buttons: ButtonPin[];
  /** Whether /boot/firmware/config.txt was read, is missing, or exists but could not be read */
  config_txt: "read" | "missing" | "unreadable";
  wlan: WlanInfo;
  /** The Pi firmware's under-voltage and throttling flags, now and since boot; null where vcgencmd is missing or unreadable (not a Pi) */
  throttled: Throttled | null;
};
export type WlanNetwork = {
  ssid: string;
  /** In percent; null if unknown */
  signal: number | null;
  /** Whether it asks for a password */
  secure: boolean;
};
export type WlanNetworks = {
  networks: WlanNetwork[];
};
export type WlanJoinRequest = {
  ssid: string;
  password: string;
};
export type ClockAnswer = {
  /** Whether the system clock was set */
  set: boolean;
  /** Why not: already_confirmed (in this boot, by network time or a phone), implausible (the phone's time before 2026-01-01 UTC), not_supported (no boot id: not a Pi), failed (the system refused). With set true, not_confirmed: the clock was set, but its confirmation not saved; the next request sets it again. Null when set and confirmed */
  reason:
    | (
        | "already_confirmed"
        | "implausible"
        | "not_supported"
        | "failed"
        | "not_confirmed"
      )
    | null;
};
export type PhoneTime = {
  /** Milliseconds since 1970-01-01 UTC (Date.now()) */
  unix_ms: number;
};
export type Visibility = "always" | "on_press" | "never";
export type Overlay = {
  /** The scene's title, at the top */
  title: Visibility;
  /** Play, pause and ride symbol */
  symbol: Visibility;
  /** Progress bar at the bottom */
  progress_bar: Visibility;
  /** Day of the recording, `Tag 03` */
  day: Visibility;
  /** Hour of the time, `14 h` */
  hours: Visibility;
  /** Minutes of the time, `14:32` */
  minutes: Visibility;
};
export type Player = {
  /** Seconds the title card shows before a scene plays; 0 starts it at once, null holds it until a time button is pressed (in attract mode it shows for the default) */
  preview_s: number | null;
  overlay: Overlay;
  /** Whether holding both scene buttons shows a ring until the service mode opens; off, nothing shows until it opens, so visitors watching do not learn the way in */
  service_ring: boolean;
  /** Clockwise degrees the picture is turned onto the screen, for a screen mounted turned */
  rotation: 0 | 90 | 180 | 270;
  /** Clockwise degrees the camera's frames are turned upright, for a camera mounted turned; the player, the camera preview and the thumbnails turn them alike */
  frame_rotation: 0 | 90 | 180 | 270;
};
export type Health = {
  ok: boolean;
};
export const {
  useGetStatusQuery,
  useStartRecordingMutation,
  useChangeIntervalMutation,
  useStopRecordingMutation,
  usePauseRecordingMutation,
  useResumeRecordingMutation,
  useListScenesQuery,
  useOrderScenesMutation,
  useChangeSceneMutation,
  useDeleteSceneMutation,
  useListTrashQuery,
  useEmptyTrashMutation,
  useRestoreSceneMutation,
  usePurgeSceneMutation,
  useRequestPreviewMutation,
  useGetSystemQuery,
  useShutdownMutation,
  useRebootMutation,
  useListWlanNetworksQuery,
  useJoinWlanMutation,
  useSetClockMutation,
  useGetPlayerQuery,
  useSetPlayerMutation,
  useResetPlayerMutation,
  useGetHealthQuery,
} = injectedRtkApi;
