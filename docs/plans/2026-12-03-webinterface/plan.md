# Zeitmaschine: web interface, priority 1

## Goal

A mobile-first web interface on the Pi that the team opens on a phone in
the installation's WLAN: see whether the recorder works and how long the
disk lasts, start and stop the live scene, edit and hide scenes, aim the
camera with a live preview, and shut the Pi down. We know it works when
every step's criteria hold in tests, the interface runs on the Mac against
demo data at a phone-sized viewport, and the Pi checklist items of step 5.8
pass on the Pi.

## Context

- The rebuild plan `docs/plans/2026-12-03-zeitmaschine/plan.md` (M1–M4) and
  the behaviour spec `docs/interaction.md` stay the source of truth for the
  player. This plan adds one spec rule (S11, step 5.1).
- On-disk contract: `docs/data-format.md`. `src/zeitmaschine/scenes.py` is
  the only code that writes it (atomic writes, `.meta.lock`).
- Recorder: `src/zeitmaschine/recorder.py` (status file
  `recorder-status.json`, `new_scene()`, camera via `camera.py`).
  Player heartbeat: `player-heartbeat.json` in the data dir (`app.py`).
- Probe results and pitfalls: `findings.md` next to this file.
- M4 (Pi integration, `zm`, systemd units) runs in parallel in the main
  checkout on `zm/4-pi`. Only step 5.8 depends on it.
- Access protection is the WLAN password (user's decision). The QR code on
  the service screen is built by another agent, outside this plan; it needs
  the URL `http://<pi-address>/` (port 80).

## Global constraints

- Work only in the worktree
  `/Users/tobiasfessler/workspace/andreaheilrath/TimelapseRecorder-web`
  (branch `zm/5-web`). Never touch the main checkout
  `/Users/tobiasfessler/workspace/andreaheilrath/TimelapseRecorder`: another
  orchestrator works there on M4.
- No push, no pull request, no merge, no deploy: those stay with the user.
- Never modify or delete existing image data. Writes to `scene.toml` go
  through `scenes.py` under `<data_dir>/.meta.lock`, re-reading the file
  inside the lock.
- The web service must not disturb playback or recording (spec P1, P5): it
  is a separate process, does its blocking file I/O off the event loop, and
  runs with low CPU and I/O priority on the Pi. It never opens the camera;
  only the recorder does.
- The web service reaches no outside network: no CDN, no external fonts,
  no telemetry (FastAPI `telemetry` all off), no update checks. Everything
  the browser loads comes from the Pi.
- Tests reach no network, no camera, no display, no real `systemctl`.
  System actions and probes are injected and faked.
- New runtime dependencies: exactly `fastapi` and `uvicorn` (no extras).
  New Python dev dependency: `httpx2`. Frontend dependencies: those named
  in step 5.4. Anything else needs a lead decision.
- Python ≥ 3.12, code runs on 3.12 and 3.13. Logging through `logging`.
- Code, comments, commits in English. Texts in the web interface in German.
- Test names carry the spec rule or the step's rule they prove
  (`test_s11_hidden_scene_not_in_catalog`, `test_preview_never_delays_capture`).
- Readability over cleverness; the M1–M4 quality rules apply.

## Decisions

| # | Decision | Why | Decided by |
| - | -------- | --- | ---------- |
| 1 | Scope = priority 1: status page, live scene start/stop/interval, scene edit (title, description, order, hidden), camera preview, shutdown/reboot | Covers the risk "nobody notices that nothing is recorded" | user |
| 2 | No PIN or login; the WLAN password protects access | Another agent sets up access; kept simple | user |
| 3 | Port 80, URL `http://<pi-address>/`; systemd grants `CAP_NET_BIND_SERVICE`, the service does not run as root | Nicer URL in the QR code | user |
| 4 | Hiding a scene is in scope, as new spec rule S11 and optional `scene.toml` key `hidden` | User's choice | user |
| 5 | Branch `zm/5-web` from `zm/3-live` (08701bf); rebased onto the accepted `zm/4-pi` before step 5.8 | Start now without waiting for M4; only deployment needs M4 | user |
| 6 | All roles on Opus | User's choice, as in M1–M4 | user |
| 7 | Live updates by Server-Sent Events (FastAPI's built-in `EventSourceResponse`), not WebSocket. Event payloads are the REST response models (`Status`, `list[SceneSummary]`), so their TypeScript types come from codegen | Data flows Pi → phone only in P1; actions are POSTs; codegen cannot type SSE items (findings) | lead |
| 8 | On connect the stream sends a snapshot of every event type, then changes; a comment line keeps it alive every 15 s | The client needs no separate initial fetch race; reconnect heals itself | lead |
| 9 | One poller task in the web process reads the files (status 1 s, catalog 2 s, system 5 s) and fans out to all clients | Cost on the Pi independent of the number of phones | lead |
| 10 | Frontend: React 19, TypeScript 7, Vite 8, Tailwind 4, shadcn (radix base), lucide-react, Redux Toolkit + RTK Query with `@rtk-query/codegen-openapi`, react-router, feature folders; no Redux slices until needed | User's stack; server state is all P1 needs | user + lead |
| 11 | `web/openapi.json`, the generated API file and the built frontend (`src/zeitmaschine/web/static/`) are committed; `./tool.sh lint` fails when any is stale | `zm update` works by `git pull`; no Node on the Pi | lead |
| 12 | Reordering by up/down buttons, no drag-and-drop library (replaced by decision 18, step 5.7b) | No dependency, works with a thumb, accessible | lead |
| 13 | Camera preview through the recorder: the web service touches `<data_dir>/preview-request`; while it is younger than 10 s the recorder writes `<data_dir>/preview.jpg` about once a second, also without a live scene | Only the recorder may hold the camera; set-up happens before a scene starts | lead |
| 14 | Thumbnails decoded with simplejpeg at reduced scale and kept in an in-memory LRU in the web process; served with `Cache-Control: immutable` | A frame file never changes once written; no disk cache to invalidate | lead |
| 15 | Look: dark theme in the installation's colours (near-black, off-white, amber accent), IBM Plex Serif for headings and IBM Plex Mono for numbers and times from `assets/fonts/`, system font for body text | Same identity as the display, readable at night | lead |
| 16 | Stop recording = `live = false` on the live scene; resuming a stopped scene is not offered in P1; stop, shutdown and reboot ask for confirmation | Keeps L1 simple; the confirmation guards against a mis-tap | lead |
| 17 | Phones joining the Pi's hotspot get the web interface as a captive portal: known probe paths redirect to it. Page GETs under a foreign host name redirect to the local address; /api answers 403 to a foreign Host | The user chose this knowing that phones then see the hotspot as 'no internet' and Android may send traffic over mobile data. The DNS wildcard that sends the probes to the Pi comes from zm/5-service | user + lead |
| 18 | Drag & drop reorder with `@dnd-kit/react` by a handle replaces decision 12; the recorder card with its controls moves to the Szenen tab | User's choice after trying it on the phone | user |
| 19 | A guide page (Anleitung) as a sub-page of System at `/system/anleitung`, reached by a row at the top of the System page; the tab bar keeps four tabs and System stays marked. The button pins come from config.txt on the device, with the defaults as fallback | The guide is rarely needed during operation; ▶\| is still open (GPIO 18 or 27), so the page shows the pins the Pi actually uses | user |
| 20 | Pause/resume and an ending step with title, description and visibility; ended scene goes first (L10, L11) | User's workflow after trying 5.7b | user |

## Models

| Role | Model | Effort |
| ---- | ----- | ------ |
| Lead | opus | high |
| Orchestrator | opus | high |
| Implementer | opus | high |
| Fix agent | opus | medium |
| Mechanical work | opus | medium |
| Review, round 1 | opus | high |
| Review, delta | opus | high |
| Review, high-risk unit | opus | high |

## Checks

| Command | What it covers | Needs | Time | Cost per run |
| ------- | -------------- | ----- | ---- | ------------ |
| `./tool.sh lint` | black, isort, pylint on `src tests tools`; from step 5.4 on also `npm --prefix web run lint` (oxlint, `tsc -b`, prettier --check) and the freshness check (`openapi.json`, generated API, `static/` equal a fresh build) | Poetry venv; from 5.4 `web/node_modules` (`./tool.sh web-init`) | ~30 s | none |
| `./tool.sh test` | pytest fast suite, incl. the web backend tests | Poetry venv | ~1 min | none |
| `npm --prefix web test` | vitest run (frontend units and components) | `web/node_modules` | ~20 s | none |
| `./tool.sh test-slow` | slow pytest suite, unchanged | Poetry venv | ~2–3 min | none |
| `./tool.sh web-build` | export `openapi.json`, run codegen, `vite build` into `src/zeitmaschine/web/static/` | both | ~10 s | none |
| `shellcheck zm deploy/*.sh` | step 5.8 only, if installed | `brew install shellcheck` (user) | seconds | none |

The full suite (`lint`, `test`, `npm --prefix web test`, `test-slow`, and
the Python 3.13 run of the fast tests as in M1–M4) runs once at the end of
the milestone. Visual check: the orchestrator opens each page at 390×844
against demo data (`tools/make_demo_scenes.py`) if it has a browser tool,
and stores screenshots in its scratchpad.

## Milestone 5: Web interface, priority 1 (branch `zm/5-web`, on `zm/3-live`)

Review units: step 5.1 alone (high risk: stored data, spec change);
step 5.2 alone (high risk: recorder, camera); steps 5.3 and 5.4 together
(the contract and both of its sides); steps 5.5 and 5.6 together; step 5.7
alone (shutdown); step 5.8 alone (high risk: system configuration, after
the rebase); step 5.9 none (mechanical).

### Step 5.1: Hidden scenes and scene-meta updates

- Goal: the data and player side of "hide a scene" and the safe writers the
  web service needs, before any web code.
- Files: `docs/interaction.md` (new rule S11, text below),
  `docs/data-format.md` (`hidden` key, the update helpers),
  `src/zeitmaschine/scenes.py`, `tests/test_scenes.py`. Commit this plan and
  `findings.md` with this step.
- S11 (German, into section 5 after S10): "**S11** Szenen, die im
  Webinterface ausgeblendet sind, gehören nicht zur Sammlung: Sie erscheinen
  weder beim Blättern noch im Ablaufmodus und zählen in `03 / 12` nicht mit.
  Wird die laufende Szene ausgeblendet, zeigt das Display die Vorschau der
  Szene, die jetzt an ihrer Stelle steht. Eine ausgeblendete Live-Szene nimmt
  weiter auf."
- Interfaces: `SceneMeta.hidden: bool = False`, read and written by the TOML
  reader and writer (a bad value is ignored with a warning, like other
  optional keys). `Catalog(data_dir, include_hidden=False)`: hidden scenes
  are left out of `scenes()` unless `include_hidden`; `SceneInfo` gets
  `hidden`. New writers, each under `.meta.lock`, re-reading inside it:
  `update_scene_meta(scene_dir, **changes) -> SceneMeta` (only `title`,
  `description`, `order`, `hidden`, `interval_s`, `live=False`; anything
  else raises `ValueError`), `set_scene_order(data_dir, ids)` (writes
  `order` 1..n in the given order; ids must be exactly the loadable scenes,
  else `ValueError`), `stop_live(data_dir) -> str | None` (sets
  `live = false` on every live scene, returns the id that was recording).
  Used by steps 5.5 and 5.6.
- Acceptance criteria:
  - S11 holds in the catalog; a hidden live scene still appears in
    `live_scenes()` for the recorder.
  - A recorder writing `start_wall` concurrently with any web update loses
    neither change (lock + re-read).
  - Title and description stay valid TOML for any text (quotes,
    backslashes, newlines in the description, umlauts); an empty title is
    refused.
  - Data written with `hidden` stays readable by the version before this
    step (unknown keys are ignored), as the compatibility rule requires.
- Tests: S11 table (hidden left out, counted out, live hidden still
  recorded); update helpers round-trip; concurrent update vs. recorder
  `start_wall` with two processes or threads; order with wrong ids refused;
  `stop_live` with zero, one and several live scenes.
- Mechanical: no

### Step 5.2: Camera preview in the recorder

- Goal: a live picture for aiming the camera, from the process that owns
  the camera, without disturbing timed captures.
- Files: `src/zeitmaschine/recorder.py`, `src/zeitmaschine/scenes.py`
  (constants `PREVIEW_REQUEST_FILE`, `PREVIEW_FILE`), `docs/data-format.md`
  (both files and the new status keys), `tests/test_recorder.py`.
- Interfaces: a preview is requested while
  `<data_dir>/preview-request` has an mtime younger than
  `PREVIEW_WINDOW_S` = 10 s (machine wall clock, injected). While requested,
  the recorder grabs a frame about every `PREVIEW_PERIOD_S` = 1 s and
  replaces `<data_dir>/preview.jpg` atomically (temp + rename, no fsync),
  scaled to at most 960 px on the long side, JPEG quality 70. Status gets
  `preview_active` (bool) and `preview_index` (counter, rises with each
  preview frame). Used by step 5.7.
- Acceptance criteria:
  - Works with and without a live scene; without one the camera is opened
    for the preview and closed again `PREVIEW_WINDOW_S` after the last
    request.
  - A due capture is never skipped or delayed by more than one preview grab;
    the capture schedule (`_due`) is unchanged by previews.
  - The preview frame is never written into a scene; `next_index()` and
    `frames.csv` are untouched by previews.
  - A camera error during a preview follows the existing backoff and
    status rules; `SIGTERM` during a preview exits as before.
  - No request file, or a stale one: behaviour and wait times exactly as
    before this step.
- Tests: fake camera and fake machine clock: preview frames appear at the
  period; capture timing with and without preview identical in a long
  simulated run; camera closed after the window without a live scene;
  preview not in the scene; error during preview.
- Mechanical: no

### Step 5.3: Web backend skeleton and the status contract

- Goal: a FastAPI service with the event stream and the status endpoint,
  served by a CLI command, with the built frontend mounted.
- Files: `pyproject.toml`, `poetry.lock` (fastapi, uvicorn; dev httpx2),
  `src/zeitmaschine/web/__init__.py`, `web/app.py` (`create_app(config,
  system)`), `web/events.py` (poller and fan-out), `web/status.py` (router,
  models), `web/system.py` (`System` protocol: temperature, throttling,
  uptime, version, power actions; `LinuxSystem` and a `FakeSystem` for
  tests), `src/zeitmaschine/config.py` (`[web]` section: `host` default
  `"0.0.0.0"`, `port` default 80), `src/zeitmaschine/__main__.py`
  (`web [--host H] [--port P]`, runs uvicorn with one worker),
  `tools/export_openapi.py`, `web/openapi.json` (repo root `web/`),
  `tool.sh` (`openapi`), `tests/test_web_status.py`.
- Interfaces: `GET /api/health` → `{"ok": true}`. `GET /api/status` →
  `Status`: recorder (state, live scene id and title, interval, last
  capture age in s from the machine clock, last error and its time,
  camera resolution), disk (free MB, `min_free_mb`, forecast days or
  null), system (CPU temperature °C or null, throttled flags or null,
  uptime s, version: package version + git commit if known), player
  (heartbeat age in s or null). `GET /api/events` (SSE): events `status`
  (payload `Status`) and `scenes` (payload `list[SceneSummary]`, defined
  in 5.6; until then an empty list), snapshot on connect, then on change.
  Static files: `src/zeitmaschine/web/static/` at `/`, any other non-`/api`
  path answers `index.html` (client routing); a missing static folder
  answers a short German placeholder page, not an error.
- Forecast rule: average size of the last 20 JPEGs of the live scene ×
  captures per day (86400 / interval) = MB per day;
  days = (free MB − `min_free_mb`) / MB per day; null without a live scene
  or with fewer than 2 frames.
- Acceptance criteria:
  - All blocking I/O runs off the event loop; one poller serves any number
    of clients; a client that disconnects is removed.
  - Missing, empty or broken `recorder-status.json` or heartbeat gives
    nulls, never a 500.
  - FastAPI telemetry off; no request leaves the machine.
  - `./tool.sh openapi` writes `web/openapi.json` deterministically.
- Tests: TestClient: status with fake files and `FakeSystem`; forecast
  table; SSE snapshot and a change pushed after a file update (fake
  clock or short poll interval); placeholder without static files; SPA
  fallback; broken status file.
- Mechanical: no

### Step 5.4: Frontend skeleton and status page

- Goal: the React app with navigation, the typed API, the live event
  client and the first real page.
- Files: `web/` (Vite project: `package.json`, `package-lock.json`,
  `vite.config.ts` with `@` alias, dev proxy `/api` → `localhost:8000`,
  `build.outDir` = `../src/zeitmaschine/web/static`, `emptyOutDir`),
  `web/openapi-config.cjs`, `web/src/app/` (store, router, layout with a
  bottom tab bar: Status, Szenen, Kamera, System), `web/src/shared/api/`
  (`baseApi.ts`, `generated.ts` from codegen, `events.ts`),
  `web/src/components/ui/` (shadcn), `web/src/features/status/`,
  `.gitignore` (`web/node_modules`), `tool.sh` (`web-init`, `web-dev`,
  `web-build`, lint additions), `src/zeitmaschine/web/static/` (built).
- Dependencies: react, react-dom, react-router, @reduxjs/toolkit,
  react-redux, lucide-react, tailwindcss, @tailwindcss/vite, shadcn's
  runtime packages (radix, class-variance-authority, clsx, tailwind-merge,
  sonner); dev: vite, @vitejs/plugin-react, typescript, oxlint, prettier,
  @rtk-query/codegen-openapi, vitest, jsdom, @testing-library/react,
  @testing-library/user-event.
- Interfaces: `events.ts` opens one `EventSource('/api/events')` for the
  app's lifetime, writes `status` into the `getStatus` cache and `scenes`
  into the `listScenes` cache with `updateQueryData`, and exposes the
  connection state (connected, reconnecting) for a small indicator in the
  layout. RTK Query `refetchOnFocus` and `refetchOnReconnect` on. Later
  features add endpoints only through codegen.
- Status page: recorder card (state as a coloured badge in German, live
  scene title, "letzte Aufnahme vor 12 s", last error), disk card (free
  space, "reicht noch für 4 Tage" or why unknown), system card
  (temperature, throttling warning, player alive), all from `Status`.
- Acceptance criteria:
  - At 390×844 every page fits the width, tap targets ≥ 44 px, dark theme
    and fonts per decision 15, no request to another host (check the
    built `index.html` and CSS).
  - A change in `recorder-status.json` shows on the open status page
    within 2 s without reload; killing and restarting the web service
    reconnects by itself and the indicator shows it.
  - `./tool.sh lint` fails when `openapi.json`, `generated.ts` or
    `static/` is stale.
- Tests: vitest: event → cache update for both event types; status
  formatting (ages, forecast, states in German); the status page renders
  each recorder state. The pytest suite serves the built `index.html`.
- Mechanical: no

### Step 5.5: Recording controls

- Goal: start, stop and retime the live scene from the phone.
- Files: `src/zeitmaschine/web/recording.py` (router),
  `src/zeitmaschine/web/app.py`, `web/openapi.json`, regenerated API,
  `web/src/features/recording/`, status page, `static/`,
  `tests/test_web_recording.py`.
- Interfaces: `POST /api/recording` `{title, interval_s}` → `new_scene()`
  (L1 handled there), returns the new scene id. `POST /api/recording/stop`
  → `stop_live()`. `PATCH /api/recording` `{interval_s}` →
  `update_scene_meta` on the live scene. Validation: title 1–80 chars after
  trimming; interval within the recorder's 1 s … 86400 s; 409 when stop or
  retime finds no live scene. German error texts in the response detail.
- Frontend: on the status page a "Neue Aufnahme" sheet (title, interval
  with presets from the README table: 10 s, 30 s, 60 s, 5 min, 30 min,
  plus free input) and, with a live scene, "Intervall ändern" and
  "Aufnahme beenden" (confirmation dialog naming the scene).
- Acceptance criteria: starting while a scene is live stops the old one
  (L1, via `new_scene`); the status page shows the new state from the
  event stream without a manual refresh; validation errors appear at the
  field.
- Tests: endpoints with a temp data dir (start, start replaces live,
  stop, stop without live → 409, retime, invalid input); vitest: the stop
  dialog must be confirmed before the request is sent.
- Mechanical: no

### Step 5.6: Scenes

- Goal: list, preview, rename, describe, reorder and hide scenes.
- Files: `src/zeitmaschine/web/scenes.py` (router, `SceneSummary`),
  `src/zeitmaschine/web/thumbs.py`, `web/events.py` (scenes event),
  `web/openapi.json`, regenerated API, `web/src/features/scenes/`,
  `static/`, `tests/test_web_scenes.py`.
- Interfaces: `GET /api/scenes` → `list[SceneSummary]` in catalog order
  with hidden scenes included (`Catalog(include_hidden=True)`, refreshed by
  the poller): id, title, description, order, live, live_fresh, hidden,
  frame_count, real duration s, first and last wall time (confirmed
  flag), thumbnail index (last frame). `GET
  /api/scenes/{id}/frames/{index}/thumb?w=` (w ∈ {160, 320, 640}) → JPEG,
  404 for an unknown scene or index. `PATCH /api/scenes/{id}` `{title?,
  description?, hidden?}` → `update_scene_meta`. `PUT /api/scenes/order`
  `{ids}` → `set_scene_order`. The live scene stays first in the catalog
  regardless of `order` (L1).
- Frontend: list of cards (thumbnail, title, "7 Tage · 12.400 Bilder",
  badges live / ausgeblendet), up/down buttons (the live scene has none),
  detail page with title, description, "Im Ablauf zeigen" switch, the slug
  in small monospace text, save with a toast.
- Acceptance criteria: an edit shows on every open phone through the
  event stream; a renamed title appears on the display's next preview card
  (player reads `scene.toml`); thumbnails decode at reduced scale (simplejpeg
  `min_factor`/`min_width`) and the LRU stays under 32 MB; no thumbnail
  request writes to the data dir.
- Tests: endpoints with demo-like scenes (list incl. hidden, patch each
  field, order, bad ids, thumb sizes and 404s, LRU bound); vitest: reorder
  buttons send the new order; hidden badge and switch.
- Mechanical: no

### Step 5.7: Camera page and system actions

- Goal: aim the camera from the phone; shut down or reboot safely.
- Files: `src/zeitmaschine/web/camera.py`, `src/zeitmaschine/web/system.py`
  (router part), `web/openapi.json`, regenerated API,
  `web/src/features/camera/`, `web/src/features/system/`, `static/`,
  `tests/test_web_camera.py`, `tests/test_web_system.py`.
- Interfaces: `POST /api/camera/preview` touches `preview-request` and
  returns `{available, age_s, recorder_state}`; `GET
  /api/camera/preview.jpg` returns the current `preview.jpg` with
  `Cache-Control: no-store`, 404 when there is none. `POST
  /api/system/shutdown`, `POST /api/system/reboot` call the injected
  `System` power actions (`LinuxSystem`: `systemctl poweroff` /
  `systemctl reboot`; on macOS and in tests: log only) after the response
  is sent. `GET /api/system` → version, host name, addresses.
- Frontend: Kamera page requests the preview every second while the page
  is visible (stops when the tab is hidden), shows the picture with its
  age and a clear German message when the recorder is not running or the
  camera fails; System page with version, addresses and the two actions,
  each behind a confirmation dialog that says what happens.
- Acceptance criteria: no preview is requested while nobody looks; a
  stale picture is marked as stale (age > 5 s); power actions run only
  after confirmation and only once per request.
- Tests: endpoints with `FakeSystem` (actions recorded, not run),
  preview present / absent / stale; vitest: polling stops when the
  document is hidden; confirmation required.
- Mechanical: no

### Step 5.7a: Captive portal answers

- Goal: a phone that joins the Pi's hotspot opens the web interface in its
  sign-in sheet (decision 17).
- Files: `src/zeitmaschine/web/captive.py` (router),
  `src/zeitmaschine/web/app.py` (includes it before the static mount),
  `tests/test_web_captive.py`.
- Behaviour: the probe paths `/generate_204`, `/gen_204` (Android,
  Chrome), `/hotspot-detect.html`, `/library/test/success.html` (Apple),
  `/connecttest.txt`, `/ncsi.txt`, `/redirect` (Windows),
  `/canonical.html`, `/success.txt` (Firefox) match in any case. GET and
  HEAD answer
  `302` with `Location: http://<address>/` and `Cache-Control: no-store`,
  whatever the Host header says. `<address>` is the local address the
  request arrived on, from ASGI `scope["server"]`: IPv6 in brackets, an
  IPv4-mapped IPv6 address (`::ffff:a.b.c.d`) as plain IPv4, `:port` only
  when the port is not 80. Without `scope["server"]` the answer is 404,
  never a fallback to the Host header: nothing may send the phone to
  another host. The routes stay out of the OpenAPI schema
  (`include_in_schema=False`), so `web/openapi.json` and the generated
  client do not change.
  Host rule (in the guard middleware): a GET or HEAD outside `/api` and
  outside the probe paths whose Host (port stripped) is not an own host
  (an IP literal, `localhost`, the host name with or without `.local`;
  a missing Host is foreign) answers `302` to the same local address with
  `Cache-Control: no-store`, or 404 without one. Every request under
  `/api` with a foreign Host answers 403, GET and `/api/events` included.
  Own hosts behave as before (incl. the `X-Zeitmaschine` rule); the probe
  paths keep their own behaviour whatever the Host.
- Acceptance criteria: every probe path redirects to the local address in
  any case and with a foreign Host header; a probe never gets 204, a body
  "Success", the Microsoft texts or the SPA HTML; a page GET or HEAD under
  a foreign Host redirects to the local address and `/api` refuses a
  foreign Host with 403 (host rule above); under an own Host the API,
  static files and the SPA fallback behave as before, with and without a
  static build;
  `./tool.sh lint` (incl. the freshness check) stays green.
- Tests: all probe paths × GET and HEAD for IPv4, IPv6, IPv4-mapped IPv6
  and a port other than 80 (Location, no-store); upper-case variants; a
  foreign Host header (`connectivitycheck.gstatic.com`); no online answer;
  `/api/health`, `/` (SPA and placeholder), an unknown path and a POST to
  a probe path unchanged under an own Host; missing `scope["server"]` →
  404; a router's DNS name (`zeitmaschine.fritz.box`) and
  `connectivitycheck.gstatic.com` on `/` and `/szenen` (GET and HEAD) →
  302 to the IP; under the IP, `localhost:5173` and `192.168.178.23:8000`
  the SPA, `/api/status`, the event stream and a POST with the header
  work; a foreign Host on `/api/status`, `/api/events` and a POST →
  403 with no power action; probe paths under an own Host still redirect.
- Step 5.9 adds to `docs/pi-checklist.md`: join the hotspot with an iPhone
  and an Android phone, the sheet opens the interface and works there, and
  after closing the sheet a browser reaches `http://<pi>/`.
- Review: together with 5.7 (one unit).
- Mechanical: no

### Step 5.7b: Recording on the Scenes tab, drag & drop reorder

- Goal: start, stop and retime where the scenes are, and reorder scenes by
  dragging them (decision 18).
- Files: `web/package.json`, `web/package-lock.json` (`@dnd-kit/react`
  ^0.5.3, which brings `@dnd-kit/dom`; the only new dependency),
  `web/src/shared/api/enhanced.ts`, `web/src/features/recording/`,
  `web/src/features/scenes/`, `web/src/features/status/`, `static/`.
  No backend or API change: `web/openapi.json` and `generated.ts` stay
  as they are.
- Frontend/Behaviour:
  - Recorder card at the top of the Szenen tab, above the list, with what
    it showed on the status page: state badge, scene, interval, last
    capture, last error and the recording controls. It reads
    `getStatus`, which the event stream keeps current.
  - Controls: "Neue Aufnahme" (primary, `Plus` icon) and "Aufnahme
    beenden" (destructive, `Square` icon) in one row of two equal
    columns; without a live scene "Neue Aufnahme" takes the whole row.
    Where both labels do not fit on one line, each button takes a line
    of its own; no label is shortened, wrapped or cut. Retiming is a
    ghost icon button with a `Pencil` (aria-label "Intervall ändern",
    44×44 px) next to the value in the "Intervall" row, shown only with
    a live scene; it opens the same sheet. The confirm buttons in the
    sheets and the stop dialog carry an icon too (`Plus`, `Check`,
    `Square`), in shadcn's `data-icon="inline-start"` style.
  - Status tab: the recorder is one compact row that links to `/szenen`:
    state badge plus "letzte Aufnahme vor …", "noch keine Aufnahme" or
    "keine Live-Szene". The Speicher and System cards stay.
  - Drag & drop replaces the up/down buttons. Only a handle drags: a
    `GripVertical` button (≥ 44×44 px) on the right of each card,
    aria-label "„<Titel>“ verschieben"; the rest of the card stays a link
    to the detail page. `useSortable` from `@dnd-kit/react/sortable`, not
    the legacy `@dnd-kit/core`/`sortable`. A drag starts immediately on
    the handle (≤ 3 px distance for touch, 5 px for the mouse; no delay);
    the handle alone has `touch-action: none`, the rest of the card
    scrolls. KeyboardSensor on the handle (Space lifts, arrows move,
    Space drops, Escape cancels). dnd-kit's screen reader texts are
    German.
  - L1: the live scene has no handle, is not sortable and stays first;
    a drop target above it is clamped to the place right below it.
    Hidden scenes sort like the others.
  - A drop sends the whole list through `orderScenes`. The list takes the
    new order at once (`onQueryStarted` + `updateQueryData` on
    `listScenes`, added with `enhanceEndpoints`); a refused move is
    undone and the server's reason shows in a toast. While a move is on
    its way the handles are disabled.
- Acceptance criteria: a dropped card stays where it was dropped until
  the event stream confirms the order; a refused move goes back and says
  why; nothing lands above the live scene; the order can be changed
  without a pointer; the controls fit a 360 px wide screen without a cut
  or wrapped label; `./tool.sh lint` (incl. the freshness check) stays
  green.
- Tests: vitest: the drop order as a pure function (L1 clamp, the live
  scene does not move, hidden scenes move); the move hook sends the whole
  list, shows the new order before the answer, disables further moves
  while in flight and rolls back with a toast on a refusal; handles per
  scene with German names, none on the live scene, none inside the link;
  recorder card on the Szenen tab with the pencil at the interval; the
  status row and its texts. jsdom has no layout, so dragging itself is
  not driven in tests.
- Review: one round; a delta round only if a fix changes behaviour.
- Mechanical: no

### Step 5.7c: Guide page (Anleitung)

- Goal: the team wires the five buttons to the right pins and knows how
  to operate the machine, from the phone (decision 19).
- Files: `src/zeitmaschine/web/buttons.py` (config.txt parser),
  `src/zeitmaschine/web/system.py` (`buttons` in `SystemInfo`),
  `src/zeitmaschine/web/app.py` (`boot_config` for `create_app`),
  `web/openapi.json`, regenerated API, `web/src/features/guide/`,
  `web/src/features/system/SystemPage.tsx` (entry row),
  `web/src/app/router.tsx`, `static/`, `tests/test_web_buttons.py`,
  `tests/test_web_system.py`, `tests/web_helpers.py`.
- Interfaces: `GET /api/system` gains `buttons`, the five buttons in
  machine order, each `{button, symbol, name, gpio, keycode, in_config}`.
  The web service reads `/boot/firmware/config.txt` (path injectable as
  `create_app(boot_config=…)`) in a thread: active `dtoverlay=gpio-key`
  lines with `gpio=` and `keycode=`; keycodes 30/31/32/17/18 map to
  ◀◀, ▶/❚❚, ▶▶, |◀, ▶|. Commented lines, other overlays, lines without
  both parameters and other keycodes are skipped; extra parameters
  (`label=e`) are ignored; with two lines for one key the first counts.
  Each button without a line falls back alone to the default of
  `deploy/config-txt.block` with `NEXT_GPIO=27` (2/3/4/17/27) and has
  `in_config = false`; a missing or unreadable file gives all five
  defaults. `[section]` filters are not evaluated.
- Frontend/Behaviour:
  - Route `/system/anleitung`; an entry row at the top of the System page
    (`BookOpen`, „Anleitung“, `ChevronRight`), the whole row a link with a
    visible focus ring. The page reads only `getSystem` and takes its
    back link as a prop, so moving it into a tab of its own touches only
    the router and Layout (and drops the entry row).
  - Board illustration: a simplified top view of the Pi 4B as inline SVG,
    no photo or copied artwork, with the positions of the official
    mechanical drawing (RP-008343), turned 90° clockwise: header on the
    right, USB and LAN pointing down, USB-C, HDMI and audio on the left,
    microSD (underside) dashed at the top. Labels USB, LAN, Strom USB-C,
    HDMI, microSD unten. The header is highlighted in amber, its pins in
    the diagram's colours; one sentence says how to lay the Pi down.
  - Pinout: the 2 × 20 header as inline SVG from a data table (gpiozero
    `pinout`, Pi 4B), in the same orientation as the board: pin 1 (3V3,
    inner row) top left, pin 2 (5V, edge row) top right. Each pin with
    its number and BCM name; the button GPIOs with symbol and name; GND,
    3V3 and 5V in their own colours, all other pins dimmed; a legend; a
    table Taste / GPIO / Pin; the pins as a list for screen readers. No
    square pad is mentioned: no official source states one.
  - Notice „Standardbelegung, auf diesem Gerät nicht gefunden.“ when no
    line was found; „Teilweise Standardbelegung: …“ naming the buttons
    that fell back, which the table marks „(Standard)“.
  - Wiring text: each button between its GPIO and any GND pin; no
    resistor, the overlay switches on the internal pull-up and reacts
    active-low; GPIO 2 and 3 have fixed 1.8 kΩ pull-ups (findings); the
    12 V button LEDs are not connected to the Pi.
  - „Tasten im Normalbetrieb“ (from interaction.md sections 3–5) and
    „Servicemodus“ (from E6/E7 on `zm/5-service`) as compact term/text
    lists in the display's symbols.
- Acceptance criteria: the page shows the pins config.txt names, so ▶| on
  GPIO 18 shows 18 (pin 12); without config.txt it shows the defaults and
  says so; both drawings fit 360–430 px without horizontal scrolling with
  legible pin numbers and BCM names; `./tool.sh lint` (incl. the
  freshness check) stays green.
- Tests: pytest, table-driven: active lines, NEXT on 18, commented lines,
  missing and unreadable file → fallback, a partial set, extra parameters
  and spaces, other overlays and unknown keycodes, hex values, a key
  twice; the route with an injected config.txt. vitest: the page renders
  the pins from the API (27 and 18), the fallback and partial notices,
  pin 1 top left and pin 2 top right from the data and in both drawings,
  the back link, the entry row links to `/system/anleitung`. No SVG
  snapshot.
- For step 5.8: a test that the fallback table equals
  `deploy/config-txt.block` with `NEXT_GPIO=27`; compare the
  Servicemodus text with the final E6/E7 after the rebase.
- Review: one round; a delta round only if a fix changes behaviour.
- Mechanical: no

### Step 5.7d-1: Recording workflow: contract, recorder, API

- Goal: pause and resume the live scene, end it with a closing step, and
  give a new recording a description (decision 20), before any UI.
  High risk: it changes the recorder loop and the stored data.
- Files: `docs/interaction.md` (L10, L11 in section 5a),
  `docs/data-format.md` (`paused`, writers table, state `paused`),
  `src/zeitmaschine/scenes.py`, `src/zeitmaschine/recorder.py`,
  `src/zeitmaschine/web/recording.py`, `src/zeitmaschine/web/scenes.py`
  (shared validators), `src/zeitmaschine/web/status.py`,
  `web/openapi.json`, regenerated API, the frontend's test fixtures for
  the new field, `static/`, `tests/test_scenes.py`,
  `tests/test_recorder.py`, `tests/test_web_recording.py`,
  `tests/test_web_status.py`.
- Spec: L10 Pause (the live scene stays live and first, no capture,
  preview still served; resume continues in the same scene; a pause of
  more than two intervals is a gap; the player treats a paused scene as a
  stale live scene, L6, and shows nothing about the pause). L11 Ending
  (whenever a recording ends, by Beenden or by a new live scene from the
  service menu or the web, the ended scene becomes the first normal
  scene; everything else keeps its relative order).
- Interfaces: `scene.toml` key `paused` (bool, written only when true);
  `scenes.pause_live(data_dir, paused) -> str | None`;
  `scenes.end_live(data_dir, listed, **changes)`, the one place a
  recording ends, under the caller's lock, used by
  `stop_live(data_dir, listed=None, **changes)` (title, description,
  hidden) and `new_scene(…, description=, listed=)`; recorder status
  `state` value `paused`. API: `POST /api/recording/pause` and
  `/resume` (409 without a live scene, a repeat is a 200 no-op),
  `POST /api/recording/stop` with an optional body
  `{title?, description?, hidden?}` checked as PATCH /api/scenes,
  `POST /api/recording` with an optional `description`;
  `Status.recorder.paused` from the live scene's meta.
- Acceptance criteria: every scene.toml write holds `.meta.lock` and
  re-reads inside it; no frame while paused; the schedule stays, so a
  short pause brings no frame forward and after a pause past the due
  time the first tick after the resume captures; no catch-up burst; a bad `paused` value is
  ignored with a warning and never stops the recorder;
  `recording_clock.py`, the player and `director.py` are unchanged; a
  refused ending field writes nothing; `./tool.sh lint` (incl. the
  freshness check) stays green.
- Tests: pytest: pause/resume and no-op writes, ending with and without
  fields, L11 placement by stop and by new_scene with no, all and some
  `order` (hidden scenes included), one lock per ending, refused fields;
  recorder with the fake camera and clock: no frames while paused, no
  extra frame from toggling, a capture at the first tick after a long
  pause, no burst, preview while paused, state
  `paused`, `paused` kept by the `start_wall` write, gap only after more
  than two intervals, bad values; API tables for 409s, no-ops, the stop
  body, 422s, the start description, a start while paused, and
  `Status.recorder.paused` with and without the recorder running.
- Review: per commit, R1 + fix, a delta round if a fix changes
  behaviour.
- Mechanical: no

### Step 5.7d-2: Recording workflow: UI

- Goal: pause, resume, end and start a recording from one card at the
  top of the Szenen tab (decision 20), on the API of step 5.7d-1.
- Files: `web/src/features/recording/`, `web/src/features/scenes/`,
  `web/src/features/status/`, `static/`.
- Frontend/Behaviour:
  - One recording card in the top slot of the scene list replaces the
    5.7b recorder card and the live scene's own row. "Läuft": latest
    thumbnail, title (link to the scene), "● Live · seit …", frames and
    interval with the 5.7b pencil, the last error, [Pausieren]
    [Beenden] (lucide `Pause`, `Square`). "Pausiert": badge "Pausiert",
    "seit HH:MM" only if the data gives it cheaply, [Fortsetzen]
    [Beenden] (`Play`, `Square`). "Keine Aufnahme": a dashed card with
    [Neue Aufnahme] across the full width. The live scene has no drag
    handle (L1).
  - Beenden opens a sheet that confirms and closes: a summary line
    (duration · frames), Titel and Beschreibung prefilled, a switch "In
    der Wiedergabe zeigen" (default on; off = hidden), "Beenden und
    speichern" (destructive, `Square`) and "Abbrechen". One
    POST /recording/stop with the body; then a toast naming the scene's
    new place with an action that opens it, and the card shows "Keine
    Aufnahme". The 5.7b StopDialog goes away.
  - Neue Aufnahme (only without a live scene) opens a sheet: Titel
    (required), Beschreibung (optional), Intervall as chips 10 s / 30 s /
    1 min / 5 min / Eigenes, a small live camera image while the sheet is
    open (the camera page's mechanism, its notice when the recorder does
    not run), how long the storage lasts at that interval if the status
    gives it without new fields, and "Aufnahme starten" (`Plus`).
  - Status tab: the compact recorder row shows "Pausiert".
- Acceptance criteria: at 360 px both two-button rows fit with their
  icons, no label cut or wrapped (report if not); `./tool.sh lint`
  (incl. the freshness check) stays green.
- Tests: vitest: the three card states with their buttons by role and
  name; the stop sheet sends title, description and hidden in one
  request; the new sheet sends the description; pause and resume call
  their endpoints.
- Review: per commit, R1 + fix, a delta round if a fix changes
  behaviour.
- Mechanical: no

### Step 5.8: Deployment on the Pi (after M4)

- Precondition: the lead reports M4 accepted. The orchestrator rebases
  `zm/5-web` onto the final `zm/4-pi`, resolves conflicts (expect
  `tool.sh`, `pyproject.toml`, `poetry.lock` (re-lock), `__main__.py`,
  `config.py`), and runs the full suite before this step.
- Goal: `zm install` and `zm update` bring the web service up on the Pi.
- Files: `deploy/zeitmaschine-web.service` (rendered at install time like
  M4's units: service user, `ExecStart … -m zeitmaschine web`,
  `AmbientCapabilities=CAP_NET_BIND_SERVICE`, `Nice=10`, `CPUWeight=20`,
  `IOWeight=20`, `MemoryMax=200M`, `Restart=always`), a polkit rule that
  lets the service user power off and reboot (only those actions), `zm`
  (install, update restarts and health-checks the web service with
  `/api/health`, rollback, status shows it), `requirements.lock`
  re-exported, `tests/test_zm.py`, `docs/pi-checklist.md` (web items).
- Acceptance criteria: re-running `zm install` changes nothing; a failing
  web health check rolls back like a failing player; the player's health
  check is unchanged; `shellcheck` clean if available.
- Tests: PATH-stub harness of M4 extended: install order, unit and polkit
  file content, update with web health check pass and fail. From step
  5.7c: a test that the guide's fallback pins (`web/buttons.py`
  `DEFAULTS`) equal `deploy/config-txt.block` rendered with
  `NEXT_GPIO=27`.
- From step 5.7d-1: zm/5-service shares recorder.py, scenes.py and
  data-format.md; the rebase must reconcile L10/L11, `paused` and the new
  state value with their side. Their `new_scene` lives in scenes.py: the
  `end_live()` call moves into it with no logic to carry over.
- Check from step 5.7c: compare the guide's Servicemodus text
  (`web/src/features/guide/GuidePage.tsx`) with the final E6/E7 after the
  rebase and adjust it.
- Mechanical: no

### Step 5.9: Docs

- Goal: the team finds and uses the web interface.
- Files: `README.md` (German section "Webinterface": URL, what each page
  does, dev setup on the Mac with `./tool.sh web-init`, `web-dev` and
  `./tool.sh run web --port 8000`), `docs/pi-checklist.md` (open on the
  phone, live update, start/stop, preview, shutdown).
- Acceptance criteria: all checks pass; the README commands work on a
  fresh clone of the branch.
- Mechanical: yes

## Not in scope

- Login or PIN (decision 2); the QR code and network set-up (another
  agent).
- Priority 2 and 3 features: exposure and white-balance lock, time from
  the phone, parameter tuning, scrubbing scenes in the browser, deleting
  to a trash folder, button test, remote control, visitor statistics,
  clip export, frame skip ranges, USB import/export, capture schedule,
  update and logs in the browser.
- Resuming a stopped scene; renaming the slug (folder).
- PWA install, HTTPS. (Drag-and-drop reordering came into scope with
  step 5.7b.)

## Open points for the user

- Tell the QR-code agent: URL `http://<pi-address>/`, port 80.
- After step 5.7: open the interface on the phone against the Mac
  (`./tool.sh run web --port 8000 --host 0.0.0.0` and the Mac's LAN
  address) and say whether look and flow fit.
- After step 5.8: run the web items of `docs/pi-checklist.md` on the Pi.
- Push, pull request and merge of `zm/5-web`.
