# Zeitmaschine: new player, live recorder and Pi deployment

## Goal

Replace the old OpenCV loop with a player that follows
`docs/interaction.md` to the letter, plays smoothly on a Raspberry Pi 4,
records a live scene in a separate service, and installs and updates on the
Pi with one command each. We know it works when every rule of the spec has a
passing test named after it, the player runs on the Mac with demo scenes, and
the Pi checklist (run later by the user) passes P1–P7.

## Context

- Behaviour spec: `docs/interaction.md` (rule IDs Z, S, L, A, E, O, P;
  parameters in section 10). It is the source of truth for behaviour.
- Research, probes, pitfalls: `findings.md` next to this file.
- Old code (`timelapse.py`, `modules/`) only shows the data layout, the
  pixel timestamp encoding, the camera setup (V4L2, MJPG) and the button
  wiring (README). It is removed in step 4.4.
- No Pi is available during implementation. Everything must be developed and
  tested on the Mac; Pi-only behaviour gets a fake in tests and an entry in
  `docs/pi-checklist.md`.

## Global constraints

- Only this repository changes. No push, no pull request, no merge into
  `main`, no deploy: those stay with the user.
- Never modify or delete existing image data. Migrations are
  non-destructive (hardlink or copy) and idempotent.
- Tests reach no network, no camera, no display and no input device. They use
  fakes; pygame tests use `SDL_VIDEODRIVER=offscreen` (or `dummy`).
- The render loop never blocks on disk I/O, decoding, the camera or the
  network. A missing frame shows the previous one and is counted.
- Runtime dependencies are limited to: `pygame-ce`, `simplejpeg`, `numpy`,
  `opencv-python-headless` (recorder only) and `evdev` (Linux only, from the
  Debian package `python3-evdev`). Dev: `pytest`, `hypothesis`, `black`,
  `isort`, `pylint`, `pre-commit`. Fonts: IBM Plex Sans and IBM Plex Mono
  (SIL OFL, license file committed). Anything else needs a lead decision.
- Python ≥ 3.12 (Mac 3.12, Pi OS Trixie 3.13). Code must run on both.
- Logging through `logging` to stderr (journald on the Pi). No `print` outside
  CLI output.
- Code, comments, commit messages in English; texts shown on the display in
  German, as in the spec.
- Test names carry the spec rule ID they prove, e.g.
  `test_z5_tap_moves_at_least_min_fahrt`. The spec changes only through the
  lead.
- Readability over cleverness: small modules, pure functions and plain
  dataclasses for the core, no global mutable state.

## Decisions

| # | Decision | Why | Decided by |
| - | -------- | --- | ---------- |
| 1 | Hold-to-scrub with acceleration and a minimum ride per press (spec Z3–Z8) | Every press must have a visible effect; no waiting to tell tap from hold | user |
| 2 | Live scene from the start, always first, stays at `JETZT` in visitor mode | User's choice | user |
| 3 | Robust time without RTC: recording time never goes backwards; wall time only shown when NTP-confirmed | No RTC in the inventory, no guaranteed network | user |
| 4 | Festival mode boots without desktop (KMSDRM, `multi-user.target`); `zm mode desktop` switches back for maintenance | Steadiest frame pacing, no desktop popups | user |
| 5 | Updates via git over the network: `zm install` once, then `zm update` with automatic rollback | User's choice | user |
| 6 | All roles on Opus | User's choice | user |
| 7 | Python + pygame-ce `_sdl2.video` + simplejpeg in a thread pool | Probe: GIL released during decode, KMSDRM in the wheel; core stays portable | lead |
| 8 | Frames stay as recorded; rotation and crop on the GPU | Same pixel count as the display; no derived cache to invalidate | lead |
| 9 | Recorder is a separate systemd service sharing only the scene folder format | A hanging camera cannot stall playback (P5) | lead |
| 10 | Scene format: `scene.toml` + append-only `frames.csv` + `<index:06d>.jpg` per scene folder | Human-readable, tolerant of power cuts, easy for the player to poll | lead |
| 11 | No read-only root filesystem; atomic writes + fsync instead | Overlay FS would make the data partition read-only too | lead |
| 12 | Poetry for development; `requirements.lock` exported with hashes and committed; the Pi installs it with pip into a venv (`--system-site-packages` for `python3-evdev`) | Follows the user's default stack without Poetry on the Pi | lead |
| 13 | Data lives outside the code checkout, default `~/zeitmaschine-data`, with a `VERSION` file for data migrations | Code updates never touch data; rollback is safe | lead |
| 14 | Button LEDs, live video at `JETZT`, frame-thinning tool, CI pipeline: out of scope | Not needed for the first festival-ready version | lead |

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
| `./tool.sh lint` | black --check (80), isort --check, pylint on `src` and `tests` | Poetry venv | ~20 s | none |
| `./tool.sh test` | pytest, fast suite (default Hypothesis profile) | Poetry venv, SDL offscreen | < 1 min | none |
| `./tool.sh test-slow` | pytest `-m slow`: long simulated runs, Hypothesis `ci` profile with many examples, render smoke tests | same | ~2–3 min | none |
| `shellcheck zm deploy/*.sh` | shell scripts | `brew install shellcheck` (user) | seconds | none |
| `./tool.sh test-install` (optional) | runs `zm install --no-systemd` in a `debian:trixie` arm64 container | Docker Desktop running (user) | ~5 min | none |

The full suite (`lint`, `test`, `test-slow`, and `shellcheck` from milestone 4
on) runs once per milestone.

## Milestone 1: Core behaviour (branch `zm/1-core`, on `main`)

The pure, dependency-free heart: everything the spec says about buttons,
time and scenes, proven by tests, with no pygame, files or clock.
Review units: step 1.1 none (setup, gated by the checks); step 1.2 alone;
steps 1.3 and 1.4 together (input gating and director share the rules E1–E6).

### Step 1.1: Project scaffold and parameters

- Goal: a Poetry project in `src/` layout with the checks from the table, and
  the spec parameters as one typed object.
- Files: `pyproject.toml`, `poetry.lock`, `tool.sh` (`init`, `run`, `test`,
  `test-slow`, `lint`, `fmt`), `.pre-commit-config.yaml`, `.gitignore`,
  `src/zeitmaschine/__init__.py`, `src/zeitmaschine/params.py`,
  `tests/conftest.py` (Hypothesis profiles `dev` and `ci`), `tests/test_params.py`.
  Commit this plan and `findings.md` with this step.
- Interfaces: gives `Params` (frozen dataclass, all values of spec section 10,
  times in seconds, speeds as multiples of `GRUND_FPS`) and
  `Params.from_mapping(dict)` for overrides from config, to every later step.
- Acceptance criteria:
  - `./tool.sh init && ./tool.sh lint && ./tool.sh test` pass on a fresh clone.
  - Defaults equal spec section 10; unknown or invalid override keys raise a
    `ValueError` naming the key.
- Tests: defaults match the spec table; overrides apply; invalid keys and
  values are rejected.
- Mechanical: no

### Step 1.2: Transport

- Goal: the time machine itself: position and speed in one scene, following
  Z1–Z13 and L2/L3 (growing length).
- Files: `src/zeitmaschine/events.py` (`Button` enum, `ButtonEvent(button,
  pressed, t)`), `src/zeitmaschine/transport.py`, `tests/test_transport.py`.
- Interfaces: `Transport(frame_count, params)` with
  `press(direction, t)`, `release(direction, t)`, `toggle_play(t)`,
  `update(t) -> None`, `set_frame_count(n)` and read-only properties
  `position` (float frame index), `frame` (int), `speed` (frames/s, signed),
  `playing`, `riding`, `at_start`, `at_end`, `bumped_at(t)` (anchor flash for
  O-rules). Time is always passed in, never read. Used by the director (1.4).
- Acceptance criteria:
  - Every row of the Z tables in the spec holds, including Z10/Z11 last-wins
    and Z8 chaining without a speed dip.
  - `SPUL_MAX` follows "whole scene in 8 s, at least `SPUL_START`".
  - Position stays within `[0, frame_count - 1]` and never NaN, for any input.
  - Growing `frame_count` keeps the position (L2).
- Tests: one table-driven test per rule group named by rule ID; a Hypothesis
  test feeding random press/release/toggle streams with random timing that
  checks the invariants (bounds, no NaN, speed returns to 1× or 0 after all
  keys are released and `MIN_FAHRT` plus `AUSROLLEN` have passed).
- Mechanical: no

### Step 1.3: Input gate

- Goal: turn raw key events into clean button events per E2–E5.
- Files: `src/zeitmaschine/input_gate.py`, `tests/test_input_gate.py`.
- Interfaces: `InputGate(params)` with `feed(raw_event) -> list[ButtonEvent]`,
  `tick(t) -> list[ButtonEvent]` (emits synthetic releases for stuck keys,
  E3), `suppress_until_release(buttons)` (called by the director on a scene
  change, S3). Raw events carry `pressed`, `repeat` and a timestamp; the gate
  drops repeats (E2), keys already down at start (E4) and keys held longer
  than `KLEMM_TIMEOUT` until their real release (E3).
- Acceptance criteria: E2–E5 hold; no event for a button is emitted twice in
  the same state (no double press, no release without press).
- Tests: rule tables for E2–E5; Hypothesis: for any raw stream the output per
  button alternates press/release, starting with press.
- Mechanical: no

### Step 1.4: Director

- Goal: scene sequence and modes: preview, playback, visitor and attract mode,
  live scene, service mode (S1–S10, L1–L7, A1–A4, E1, E6, O1–O7 as data).
- Files: `src/zeitmaschine/director.py`, `src/zeitmaschine/view.py`,
  `tests/test_director.py`, `tests/test_simulation.py`.
- Interfaces: takes `SceneInfo` items (id, title, description, frame_count,
  is_live, live_fresh, duration text inputs) from a catalog protocol that M2
  implements; `Director(catalog, params)` with `handle(event)`, `update(t)`,
  `view(t) -> View`. `View` is a frozen dataclass the renderer draws without
  logic of its own: current scene and frame index, preview card (texts,
  alpha), overlay (symbol, progress 0..1, time label inputs, `JETZT`, alpha,
  bump flash), pause symbol, crossfade alpha, service screen data. Calls
  `InputGate.suppress_until_release` on a scene change.
- Acceptance criteria: every S, L, A, E1, E6 and O rule that describes
  behaviour or visibility holds in `View`; the director never raises for an
  empty catalog (S10) and recovers when scenes appear later.
- Tests: rule tables per rule ID with a fake catalog and a fake clock;
  `test_simulation.py` (marked `slow`): Hypothesis drives hours of simulated
  time with random button streams and catalog growth and checks: no
  exception, frame index valid for its scene, attract mode reached after
  `INAKTIV_TIMEOUT` without input, every scene visited in attract mode.
- Mechanical: no

## Milestone 2: Player on the Mac (branch `zm/2-player`, on `zm/1-core`)

A playable application on the Mac with demo scenes and keyboard input, built
the way it will run on the Pi.
Review units: step 2.1 alone (stored data format); step 2.2 alone
(concurrency); steps 2.3 and 2.4 together.

### Step 2.1: Scene format and catalog

- Goal: the on-disk contract shared by player, recorder (3.2) and migration
  (4.2).
- Files: `docs/data-format.md`, `src/zeitmaschine/scenes.py`,
  `tools/make_demo_scenes.py`, `tests/test_scenes.py`.
- Format: data dir with `VERSION` (integer, starts at 1) and `scenes/<slug>/`
  holding `scene.toml` (title, optional description, optional order,
  `live` flag, capture interval, optional crop in pixels, optional confirmed
  start wall time), `frames.csv` (append-only: index, file, elapsed seconds,
  wall time ISO 8601 or empty, wall-time-confirmed flag, gap-before flag) and
  `<index:06d>.jpg`. A truncated or malformed last line is ignored.
- Interfaces: `Catalog(data_dir)` implements the director's catalog protocol;
  `load_scene(path) -> Scene` with frame paths and per-frame time info;
  `Scene.reload_if_changed()` (cheap `stat` check) for the live scene in 3.3.
  Ordering: live scene first, then `order`, then start time, then slug.
- Acceptance criteria: scenes without readable frames are skipped with a log
  line (S10); the demo tool writes 3 scenes (one live, one long with 2,000+
  frames, one short) into a given folder in under a minute on the Mac.
- Tests: format round-trip; truncated last line; ordering; broken scene
  skipped; `reload_if_changed` picks up appended lines only.
- Mechanical: no

### Step 2.2: Frame loader

- Goal: decoded frames ready before they are needed, without ever blocking
  the render loop.
- Files: `src/zeitmaschine/frames.py`, `tests/test_frames.py`.
- Interfaces: `FrameLoader(decode, workers, cache_bytes)` with
  `want(scene_id, index, direction, speed)` (non-blocking, schedules the
  frame and a prefetch window ahead in the direction of travel, sized by
  speed), `get(scene_id, index) -> Frame | None` (the newest available frame
  at or before the wanted one in travel order), `stats()` (late frames, cache
  bytes, decode times). Stale requests (other scene, far behind) are dropped
  before decoding. `decode` is injected (simplejpeg by default, with
  `min_factor` scaling when a frame is larger than the display).
- Acceptance criteria: `want` and `get` never wait on a decode; memory stays
  under `cache_bytes`; a scene switch cancels pending work of the old scene;
  worker count and cache size come from config.
- Tests: with a fake decoder that sleeps and records calls: ordering of
  prefetch, cancellation on scene switch, cache bound, `get` returns the
  nearest earlier frame while the wanted one is pending, no work after
  `close()`.
- Mechanical: no

### Step 2.3: Renderer

- Goal: draw a `View` and a frame with the visual identity of the spec.
- Files: `src/zeitmaschine/renderer.py`, `assets/fonts/` (IBM Plex Sans,
  IBM Plex Mono, OFL license), `tests/test_renderer.py`.
- Interfaces: `Renderer(display_config)` using `pygame._sdl2.video`
  (`Window`, `Renderer(vsync=True)`, streaming `Texture`), with
  `draw(view, frame)` and `present()`. Display config: size, fullscreen,
  rotation 0/90/180/270, per-scene crop from `scene.toml`. All layout is in
  logical (portrait) coordinates; one transform maps to the physical screen.
  Text textures are cached and rebuilt only when their text changes.
- Acceptance criteria: overlay, pause symbol, `JETZT`, progress bar with bump
  flash, preview card over the dimmed first frame, crossfade, service screen
  all drawn from `View` alone; black and off-white with an optional amber
  accent; nothing drawn when `View` says nothing is visible (O1).
- Tests (offscreen driver): with overlay alpha 0 the output equals the frame;
  with overlay visible the bottom band differs; rotation 90 puts the
  progress bar on the physical side the config implies; preview text appears.
- Mechanical: no

### Step 2.4: App loop, keyboard input, timing stats, bench

- Goal: `python -m zeitmaschine play` runs the whole thing on the Mac.
- Files: `src/zeitmaschine/app.py`, `src/zeitmaschine/inputs.py` (keyboard
  source via pygame events: a/s/d/w/e as on the Pi overlay; Esc quits only
  with `--dev`), `src/zeitmaschine/config.py` (data dir `config.toml`:
  display, params overrides, workers, cache size, key map), `src/zeitmaschine/__main__.py`
  (subcommands `play`, `bench`), `tests/test_app.py`.
- Interfaces: input sources yield the raw events the gate (1.3) takes. The
  loop: drain input → gate → director → loader `want` → renderer `draw` →
  `present` (vsync). Every 60 s it logs frame-interval p50/p99, late frames
  and decode times. The player writes a heartbeat file in the data dir every
  few seconds (used by `zm update` in 4.3).
  `bench --seconds N` plays and scrubs a real scene by script and prints
  P1/P2 PASS/FAIL with the numbers.
- Acceptance criteria: on the Mac with demo scenes, `play --windowed` shows
  preview, playback, scrub and scene switch from the keyboard; `bench`
  reports numbers; `test_app.py` runs the loop for 300 simulated frames on
  the offscreen driver with a scripted input source and checks the
  heartbeat and that no exception occurs.
- Mechanical: no

## Milestone 3: Recorder and live scene (branch `zm/3-live`, on `zm/2-player`)

Recording as its own service, robust against power cuts and a missing clock,
and the player following the live scene.
Review units: step 3.1 alone (high risk: stored time data); step 3.2 alone
(high risk: stored data, camera, shutdown); step 3.3 alone.

### Step 3.1: Recording clock

- Goal: per-frame time stamps that follow L8 and L9.
- Files: `src/zeitmaschine/recording_clock.py`, `tests/test_recording_clock.py`.
- Interfaces: pure function
  `next_stamp(last: Stamp | None, scene_start: StartInfo, wall_now, wall_confirmed, mono_now, interval) -> Stamp`
  with `Stamp(elapsed, wall, wall_confirmed, gap_before)`. `wall_confirmed`
  comes from the caller (3.2 reads `timedatectl show -p NTPSynchronized`).
- Acceptance criteria: `elapsed` never decreases; within one recorder run it
  follows the monotonic clock; after a restart with an unconfirmed clock it
  continues at `last.elapsed + interval` with `gap_before=True`; after a
  restart with a confirmed clock and a confirmed scene start it uses the
  wall clock; wall time is marked confirmed only when the clock was.
- Tests: table of restart and clock-jump cases (backwards, forwards,
  standing still, first confirmation mid-scene); Hypothesis: any sequence of
  restarts and clock values keeps `elapsed` non-decreasing.
- Mechanical: no

### Step 3.2: Recorder service

- Goal: capture into the live scene every interval, without ever leaving a
  broken frame or index line behind.
- Files: `src/zeitmaschine/recorder.py`, `src/zeitmaschine/camera.py`
  (OpenCV V4L2 MJPG adapter, same settings as the old code; `FakeCamera` for
  tests), CLI subcommands in `__main__.py`: `record`, `scene new "<Titel>"
  [--interval S]`, `scene list`; `tests/test_recorder.py`.
- Interfaces: writes the format of 2.1. Frame write order: JPEG to a temp
  file, fsync, rename, then append the `frames.csv` line and fsync. Writes
  `recorder-status.json` (last capture time, last error, free disk) for the
  service screen. `scene new` creates a scene and makes it the only live one.
- Acceptance criteria: a crash between any two write operations leaves a
  scene the catalog loads without error (an orphan JPEG without index line is
  ignored and its index reused or skipped consistently); capture stops with a
  logged error below a free-space threshold and resumes above it; a camera
  that fails or disappears is retried with backoff without exiting;
  `SIGTERM` finishes the current write and exits 0.
- Tests: fake camera and a temp data dir; crash injection at each write
  stage; disk-full path via an injected free-space function; retry/backoff
  with a fake clock; `scene new` live-flag switching.
- Mechanical: no

### Step 3.3: Live scene in the player

- Goal: the player follows the live scene as it grows (L2–L7).
- Files: `src/zeitmaschine/scenes.py`, `src/zeitmaschine/app.py`,
  `src/zeitmaschine/director.py` (wiring only, rules exist since 1.4),
  `tests/test_live.py`.
- Interfaces: the app polls `Scene.reload_if_changed()` for the live scene
  every 2 s, passes the new frame count and freshness (newest frame younger
  than `LIVE_FRISCH`, from `recorder-status.json` or the last index line) to
  the director; the service screen shows recorder status.
- Acceptance criteria: with a recorder running against `FakeCamera` at a
  short interval, the player's live scene grows without a position jump; a
  visitor at `JETZT` sees each new frame; a stopped recorder makes the scene
  non-live after `LIVE_FRISCH`.
- Tests: integration test (marked `slow`) running recorder and catalog in one
  process with a fake camera and a fake clock.
- Mechanical: no

## Milestone 4: Pi integration, migration, deployment (branch `zm/4-pi`, on `zm/3-live`)

Everything that only the Pi can fully prove: input device, old data, install
and update. Last because it cannot be tested end to end on the Mac.
Review units: step 4.1 alone; step 4.2 alone (high risk: existing data);
step 4.3 alone (high risk: system configuration, boot, rollback); step 4.4
none (docs and removal, mechanical).

### Step 4.1: evdev input source

- Goal: read the GPIO buttons on the Pi with press and release.
- Files: `src/zeitmaschine/inputs.py`, `tests/test_inputs_evdev.py`.
- Interfaces: `EvdevSource(key_map)` finds `gpio-keys` devices by name and
  capabilities, grabs them exclusively, reads in a thread and yields the raw
  events of 1.3 with kernel timestamps converted to the app clock. Imported
  only on Linux. Without a device it logs once and the app falls back to the
  keyboard source.
- Acceptance criteria: key map from config (default keycodes 30, 31, 32, 17,
  18 as in the README overlay); value 2 (repeat) passed as repeat; device
  loss logged and re-scanned without crashing.
- Tests: fake `evdev` module objects; mapping, repeat, device loss.
- Mechanical: no

### Step 4.2: Data migrations and legacy import

- Goal: bring the existing `projects/` folders into the new format without
  touching them, and give future format changes a safe path.
- Files: `src/zeitmaschine/migrations/__init__.py` (runner),
  `src/zeitmaschine/migrations/m001_import_legacy.py`, CLI `migrate
  [--legacy-dir PATH] [--dry-run]`, `tests/test_migrations.py`.
- Interfaces: the runner reads `VERSION`, applies pending migrations in
  order, writes `VERSION` after each success. Migration 1 imports each
  `projects/<name>/image_<n>.jpg` (default legacy dir
  `~/TimelapseRecorder/projects`, overridable) as a scene: hardlink, or copy
  across filesystems; `elapsed` decoded from the pixel stamp (the decoding of
  the old `project_manager.py`, ported), wall time from file mtime marked
  unconfirmed, crop of the 15 px stamp border in `scene.toml`, title from the
  folder name. No legacy scene becomes live.
- Acceptance criteria: originals unchanged (byte compare and mtime); a second
  run changes nothing; a run interrupted mid-scene completes on the next run;
  `--dry-run` writes nothing and lists what it would do; projects with
  missing or unreadable frames are imported without them and logged.
- Tests: a fixture builds an old-layout folder with JPEGs stamped by the old
  encoding (ported from `camera_capture.py` into the test); round-trip of
  decoded elapsed time within JPEG tolerance; idempotence; interruption;
  dry run.
- Mechanical: no

### Step 4.3: `zm` install, update and rollback

- Goal: one command to set up a fresh Pi, one to update it, with automatic
  rollback.
- Files: `zm` (bash, repo root), `deploy/zeitmaschine-player.service`,
  `deploy/zeitmaschine-recorder.service`, `deploy/config-txt.block`,
  `requirements.lock` (exported with hashes by
  `poetry export -f requirements.txt --only main -o requirements.lock`),
  `tool.sh` gets `lock` and `test-install`, `tests/test_zm.py`.
- Behaviour:
  - `zm install`: apt packages (`python3-venv`, `python3-evdev`, `git`),
    venv with `--system-site-packages`, `pip install -r requirements.lock`,
    user in groups `video`, `render`, `input`, the gpio-key block written
    between marker lines into `/boot/firmware/config.txt` (backup first,
    idempotent), data dir created, `migrate`, systemd units installed and
    enabled, hardware watchdog drop-in, festival mode set. Re-running changes
    nothing.
  - `zm update`: refuse on a dirty tree; remember `HEAD`; `git pull
    --ff-only`; reinstall the lock if it changed; `migrate`; restart both
    services; health check (player active and heartbeat newer than 15 s
    within 30 s); on failure check out the remembered commit, reinstall,
    restart, and exit non-zero with the reason. Data migrations are not
    reverted; they must stay readable by the previous version (documented
    rule in `docs/data-format.md`).
  - `zm rollback`, `zm status` (services, last capture, free disk, version),
    `zm logs`, `zm mode festival|desktop`, `zm bench`, `zm scene …` and
    `zm migrate` (pass-through to the Python CLI).
  - Every subcommand supports `--dry-run`, printing the commands instead of
    running them.
- Acceptance criteria: `shellcheck` clean; `tests/test_zm.py` runs `zm` with
  stub `git`, `systemctl`, `apt-get`, `sudo` and `pip` on `PATH` and proves
  the install order, idempotent config.txt edit (on a temp copy), the update
  happy path and the rollback path; optional `./tool.sh test-install` passes
  when Docker is running.
- Tests: as in the criteria.
- Mechanical: no

### Step 4.4: Docs and removal of the old code

- Goal: a README that gets someone from a fresh SD card to a running
  installation, the Pi checklist, and no old code left.
- Files: `README.md` (rewrite: hardware, wiring, flashing Pi OS Trixie
  64-bit, `git clone`, `./zm install`, recording a new live scene, service
  mode, update, troubleshooting), `docs/pi-checklist.md` (first run on the
  Pi: bench P1/P2, latency P3/P4 by hand, recorder P5, 24 h soak P6, power
  cut P7, buttons and GPIO 18/27 question, KMSDRM start), delete
  `timelapse.py`, `modules/`, `camera_stream.py`, `reduce_project_frames.py`,
  `config.json`, `requirements.txt`.
- Acceptance criteria: all checks pass; `git grep -n "modules\.\|timelapse\.py\|cv2.imshow"`
  finds nothing outside `docs/plans/`.
- Mechanical: yes

## Not in scope

- Button LEDs (wiring and 12 V supply unknown; IRLZ44N MOSFETs are in the
  inventory for later).
- Live camera video at `JETZT`.
- The frame-thinning tool (`reduce_project_frames.py`); it is removed, git
  history keeps it.
- CI pipeline (GitHub repo; can follow later).
- A port to another language; only if the Pi bench fails.

## Open points for the user

- Run `docs/pi-checklist.md` on the Pi after milestone 4; the bench decides
  whether P1/P2 hold.
- `brew install shellcheck` on the Mac, and start Docker Desktop if the
  optional install test should run.
- Display model, resolution, refresh rate and rotation for `config.toml`.
- Which GPIO is "next scene": 18 (README) or 27 (overlay line).
- Titles and descriptions of the scenes (`scene.toml`).
- Push, pull requests and merges of the four branches.
