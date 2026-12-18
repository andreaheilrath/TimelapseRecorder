# Real time in the overlay

## Goal

The time label in the player overlay (bottom right) gets one meaning: the
real time of day. Today `Tag 03 · 14:32` is the clock time when network time
confirmed the Pi's clock, and hours since the start of the recording day
when not; both look alike, and at a festival (hotspot, no internet, no RTC)
the clock is almost never confirmed. After this work:

1. Without a confirmed time the label shows no clock time, only `Tag 03`;
   the day counts from midnight when the start is known.
2. Frames recorded while the clock was unconfirmed get their real time back
   once the clock is confirmed later in the same boot (back-filling).
3. Opening the web interface on a phone sets the Pi's clock from the phone
   and counts it as confirmed until the next reboot.

We know it works when the player shows `Tag 02 · 09:15` for a frame taken
on the second calendar day at 09:15, also for frames taken before the
phone was connected, and only `Tag 02` for frames from a boot whose clock
was never confirmed.

## Context

- Spec: `docs/interaction.md` O6, O10 (overlay), L8, L9 (time stamps), E6
  (service mode shows the clock while unconfirmed). Data format:
  `docs/data-format.md` (`frames.csv`, `scene.toml` `start_wall`,
  `recorder-status.json`, Compatibility). Web API: `docs/web-contract.md`.
  Pi checks: `docs/pi-checklist.md`.
- Label today: `player/view.py` `time_label`, `day_text`, `clock_text`
  (with `by_day`); `player/director.py` `_time_parts`. Day comes from
  `FrameTime.elapsed_s` (catalog `since_start`), so a day is a 24 h block
  from the recording start, not a calendar day.
- Stamps: `recorder/recording_clock.py` `next_stamp`: within one recorder
  run `elapsed_s` follows the monotonic clock; at a restart it uses
  `wall − start_wall` when confirmed, else `last + MIN_RESTART_STEP_S`
  (lags behind). `recorder/recorder.py` `clock_confirmed()` asks
  `timedatectl show -p NTPSynchronized`; macOS counts as confirmed.
  `_write_start_wall` writes `start_wall` only from a confirmed first frame.
- `frames.csv` is append-only and never rewritten (data-format "Write
  order"); the raw `wall` is always written, `wall_confirmed` says whether
  it may be shown. Catalog (`core/scenes/catalog.py`) computes
  `since_start` per frame: `wall − start_wall` for confirmed frames, else
  `elapsed_s` plus the lag of the last confirmed frame before it.
- Compatibility rule (data-format): data written by version N must stay
  readable by N−1; new columns and keys are fine, renamed or changed
  meaning are not. A new file in a scene folder is ignored by old readers.
- Web service: runs as the Zeitmaschine user with
  `AmbientCapabilities=CAP_NET_BIND_SERVICE` (`deploy/zeitmaschine-web.service`);
  reboot/poweroff go through polkit (`deploy/zeitmaschine.rules`). The
  frontend (`web/`, React + Vite) shows no clock state today.
- Measured in this checkout: `./tool.sh lint` 30 s, clean;
  `./tool.sh test` 7 min 20 s, 2053 passed; `npm --prefix web test -- --run`
  5 s.
- Linux facts the design rests on (not probed here, Mac only; verified on
  the Pi in step 3.4): `CLOCK_MONOTONIC` (`time.monotonic()`) runs on
  across process restarts within one boot and restarts at boot;
  `/proc/sys/kernel/random/boot_id` changes per boot; `time.clock_settime`
  on `CLOCK_REALTIME` needs `CAP_SYS_TIME`, which a systemd unit can grant
  with `AmbientCapabilities`; `timedatectl set-time` refuses while NTP is
  enabled, so it is not used. After a power cut the Pi's clock comes back
  at the last saved time (fake-hwclock / timesyncd), which is never later
  than the real time.

## Global constraints

- Scope: this repository only, in the worktree
  `/Users/tobiasfessler/workspace/andreaheilrath/TimelapseRecorder/.claude/worktrees/zm-real-time`.
- No push, no merge, no merge or pull request, no deploy, nothing on the
  Pi: those stay with the user.
- `frames.csv` stays append-only and is never rewritten; existing columns
  and `scene.toml` keys keep their meaning (Compatibility rule). New data
  goes into a new file or new optional keys.
- A rolled-back player (previous version) must still load every scene
  written by the new code.
- No new runtime dependency (Python or npm) without a ruling in the ledger.
- The spec (`docs/interaction.md`) is German, the other docs English, as
  today. Every behavior change updates the spec IDs it touches in the same
  milestone.
- Unit tests reach no network and do not touch the real system clock or
  `/proc`; clocks, boot id and the clock setter are injected.
- Commits: conventional style with a scope, as in `git log`
  (`feat(player): …`, `docs(service): …`, `fix(...): review round 1`).
  The pre-commit hooks must pass.
- Generated files (`web/openapi.json`, `web/src/shared/api/generated.ts`,
  `src/zeitmaschine/web/static/`) are rebuilt with `./tool.sh web-build`
  and committed with the change that needs them.

## Decisions

| # | Decision | Why | Decided by |
| - | -------- | --- | ---------- |
| 1 | Without a confirmed (or back-filled) time the label shows no clock part; with the day on „Nie“ it shows nothing (progress bar only) | One meaning for `14:32`; elapsed hours looked like a clock time | user |
| 2 | The day counts calendar days in the Pi's local time zone from the date of `start_wall`; without `start_wall` it stays 24 h blocks from `since_start` | A visitor's "day 2" is a calendar day; without a known start there is no date to count from | user (from midnight), lead (fallback) |
| 3 | With `start_wall` known, an unconfirmed frame's day uses the date of `start_wall + since_start` | One rule for every frame; `since_start` never runs ahead of real time and never backwards, so the day never jumps back | lead |
| 4 | Phone time is sent automatically when the web interface opens; the Pi takes it only while its clock is not confirmed in this boot; refuses times before 2026; no check against the Pi's clock, because one wrong phone ahead would lock out every later phone | Nobody forgets it; it heals itself: a wrong phone spoils one boot, a reboot and a right phone heal it | user (automatic), lead (floor, after review) |
| 5 | A confirmation (NTP or phone) holds until the next reboot: a marker file with the boot id | NTPSynchronized can drop hours after the last sync without network although the clock stays good to seconds; a reboot loses the clock, so the boot id is the right lifetime | lead |
| 6 | Back-filling is computed when reading, from a new append-only per-scene file `clock.csv`; `frames.csv` is not rewritten | Keeps the append-only rule, survives power cuts, a rolled-back player ignores the file | lead |
| 7 | Back-filling covers every recorder run of the same boot, not only the current run | The recorder restarts within a boot (crash, mode switch); the monotonic clock is boot-wide, so those frames can be filled too | lead |
| 8 | The web service sets the clock itself with `time.clock_settime` and `CAP_SYS_TIME` in its unit | One call, no polkit rule with a free-form unit name, no NTP toggling; the WLAN password is already the only protection of the web interface | lead |
| 9 | All roles on Opus | User's choice | user |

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
| `./tool.sh lint` | black, isort, pylint, frontend lint and types, generated files current | `web/node_modules` (a symlink to the main checkout's, already there) | 30 s | none |
| `poetry run pytest tests/<file>.py` | the tests of the files a step touches | none | seconds | none |
| `npm --prefix web test -- --run` | frontend unit tests | `web/node_modules` | 5 s | none |
| `./tool.sh web-build` | regenerates `openapi.json`, API client, `static/` | `web/node_modules` | ~30 s | none |
| `./tool.sh test` | full Python suite (2053 tests today) | none | 7 min 20 s | none |

The full suite runs once per milestone, after the last step, and on the
final state after review fixes. Steps run the test files they touch.

## Data format of `clock.csv` (milestone 2)

Fixed here because it is stored data. Per scene folder, next to
`frames.csv`, UTF-8 CSV as Python's `csv` writes it, created like
`frames.csv` (header in a temp file, hard-linked, folder fsynced) and
appended like it (line appended, flushed, fsynced; a cut last line is
ended before the next one and ignored by readers).

```
kind,boot_id,mono_s,index,elapsed_s,wall
run,6f1c…,812.4,120,86412.0,
confirmed,6f1c…,9301.2,,,2026-07-03T14:02:11+02:00
```

- `run`: written by the recorder before the frame line of the first frame
  of a run: the first frame after the recorder took up the scene, and any
  frame whose `elapsed_s` does not follow the monotonic clock from the
  previous frame (the fallback path in `Recorder._stamp`). `mono_s` and
  `elapsed_s` are that frame's monotonic time and `elapsed_s`; `index` is
  its `index` column. Within a run, a frame's monotonic time is
  `mono_s + (elapsed_s_frame − elapsed_s_run)`.
- `confirmed`: written by the recorder once per boot and scene, as soon as
  the clock is confirmed while the scene has a `run` line of this boot and
  no `confirmed` line of this boot yet: `mono_s` and `wall` read together
  (wall with UTC offset) on a confirmed clock.
- A frame belongs to the run with the greatest `index` not above its own
  (the later line wins on equal indices). A frame whose `wall_confirmed` is
  0 and whose run has a `confirmed` line of the same boot gets
  `wall = confirmed.wall − (confirmed.mono_s − frame_mono)` and counts as
  confirmed. Frames without a run, of another boot, or confirmed already
  stay as they are. Lines that do not parse are skipped with a warning
  (S10 tolerance).
- A boot whose clock is never confirmed leaves its frames unconfirmed for
  good.

## Milestone 1: One meaning for the label (branch `zm/time-1-display`, on `zm/5-service`)

The label shows a clock time only when it is real, and the day counts
calendar days. No stored data changes.
Review units: steps 1.1 to 1.3 together.

### Step 1.1: The day counts from midnight

- Goal: `Tag NN` is the calendar day of the frame since the date of
  `start_wall`, by decisions 2 and 3.
- Files: `core/scenes/catalog.py` (`FrameTime` gets the day, or the
  data to compute it; computed where `start_wall` is known),
  `player/view.py` (`day_text` takes the day), `player/director.py`,
  tests in `tests/test_scenes.py` / `tests/test_director.py` /
  `tests/test_live.py` where the day is asserted today.
- Interfaces: gives step 1.2 a `FrameTime` that says the day and whether
  the wall time may be shown; milestone 2 changes only which frames count
  as confirmed, not this rule.
- Acceptance criteria:
  - Start 2026-07-01 22:00 local, frame 2026-07-02 01:00 confirmed: `Tag 02`.
  - Start 2026-07-01 08:00, frame 2026-07-01 23:59: `Tag 01`.
  - Across a DST change (start in CEST, frame in CET) the day follows the
    local date of the frame.
  - Unconfirmed frame with `start_wall` known: day of
    `start_wall + since_start`; a scene whose frames go confirmed,
    unconfirmed (after a restart), confirmed never shows a smaller day
    after a larger one.
  - Without `start_wall`: `floor(since_start / 86400) + 1`, as today.
  - The preview card's duration (S6) and the live line are unchanged.
- Tests: the rules above, table-driven where they share a shape; the local
  time zone pinned in the test (e.g. `TZ=Europe/Berlin` with `time.tzset`).
- Mechanical: no

### Step 1.2: No clock time without a confirmed time

- Goal: the label shows the clock part only for a confirmed wall time
  (decision 1); hours and minutes since the start are gone.
- Files: `player/view.py` (`clock_text`, `time_label`; `by_day` and the
  elapsed branch removed), `player/director.py` (`_time_parts`),
  `tests/test_director.py`, `tests/test_renderer.py` if they assert
  elapsed hours.
- Interfaces: takes `FrameTime` from 1.1.
- Acceptance criteria:
  - Confirmed: `Tag 03 · 14:32`; minutes off: `Tag 03 · 14 h`; day on
    „Nie“: `14:32`.
  - Unconfirmed: `Tag 03` only, whatever hours and minutes are set to; day
    on „Nie“: no label (progress bar only).
  - `JETZT` (O7) shows as before: once day or hours are visible.
  - Per-element fading (O10 „Immer“ / „Bei Tastendruck“) works as before
    for the parts that show.
  - No code path is left that formats elapsed hours as a clock time.
- Tests: one table over (confirmed?, day/hours/minutes visibility) →
  label; `JETZT` unchanged.
- Mechanical: no

### Step 1.3: Spec and texts

- Goal: the spec and every user-facing text describe the new label.
- Files: `docs/interaction.md` (O6, O10, and any line that mentions
  hours since the start), `web/src/features/system/overlay.ts` and
  `web/src/features/guide/` if their texts describe the hours; rebuild
  `static/` if the frontend changed.
- Acceptance criteria: O6 says: confirmed → `Tag 03 · 14:32`, the day from
  midnight of the start date; unconfirmed → `Tag 03` only; no start →
  24 h blocks; no time info → progress bar only. O10 no longer describes
  hours counting within the day or through. `grep -rn "62 h\|62:05\|14:05"
  docs web/src` finds nothing that describes the old behavior.
- Mechanical: yes (docs), gate: the grep above plus `./tool.sh lint`.

## Milestone 2: Back-filling (branch `zm/time-2-backfill`, on `zm/time-1-display`)

Frames of a boot get their real time once the clock is confirmed in that
boot. High risk: stored data and power-cut safety.
Review units: step 2.1 alone; step 2.2 alone; step 2.3 with 2.4.

### Step 2.1: `clock.csv` and the back-fill rule

- Goal: the file format above, with writer, tolerant reader and a pure
  function that applies back-filling to a list of frame entries.
- Files: new `core/scenes/clock.py` (or next to `format.py`, following its
  write helpers: temp file, hard link, fsync, cut-line handling), tests in
  new `tests/test_clock_file.py`; `docs/data-format.md` (Layout, a
  `clock.csv` section, Write order, Reading and tolerance, Compatibility:
  a rolled-back player ignores the file).
- Interfaces: gives 2.2 `append_run(...)`, `append_confirmed(...)`,
  `read_clock(scene_dir)`; gives 2.3 `backfill(entries, clock_lines) ->
  entries` that returns entries with `wall` and `wall_confirmed` set for
  back-filled frames, others unchanged.
- Acceptance criteria:
  - The format and the frame-to-run rule exactly as in "Data format of
    `clock.csv`".
  - A cut last line, a line with a bad field, a missing file: no exception;
    the bad line is skipped and logged once.
  - Back-filled wall times keep the UTC offset of the `confirmed` line.
  - A frame already confirmed in `frames.csv` is never changed.
  - Two runs of the same boot (a recorder restart) are both filled from
    one `confirmed` line; a run of another boot is not.
- Tests: format round trip, tolerance cases, the back-fill rules, one
  table for frame-to-run assignment.
- Mechanical: no

### Step 2.2: The recorder writes runs and confirmations; confirmation holds per boot

- Goal: the recorder writes `run` and `confirmed` lines, the per-boot
  marker makes a confirmation hold until reboot (decision 5), and
  `start_wall` is filled from a back-filled first frame.
- Files: new `core/clock.py` (boot id from `/proc/sys/kernel/random/boot_id`,
  None where there is none; `clock_confirmed()` moved here from
  `recorder/recorder.py`, now: marker of this boot, else timedatectl, which
  writes the marker with source `ntp`); marker
  `<data_dir>/clock-confirmed.json` (`boot_id`, `source` `ntp`|`phone`,
  `wall`), replaced atomically like `recorder-status.json`;
  `recorder/recorder.py` (`Machine` gets the boot id; `_step`, `_stamp`,
  `_take_up`, `_write_start_wall`); `tests/test_recorder.py`;
  `docs/data-format.md` (marker file, Layout); `docs/interaction.md` L8,
  L9.
- Interfaces: takes 2.1's writers; gives 3.1 `core/clock.py` with the
  marker reader/writer and `clock_confirmed()`.
- Acceptance criteria:
  - The first frame after a take-up and every frame after the stamp
    fallback get a `run` line before their frame line; others do not.
  - When the clock becomes confirmed (at a capture or in `_check_clock`)
    and the live scene has a `run` line of this boot but no `confirmed`
    line of this boot, one `confirmed` line is written; never a second one
    in the same boot, also across a recorder restart.
  - The `confirmed` line's wall and monotonic time are read after the
    clock was found confirmed (the existing "check before reading the
    wall" order).
  - A missing `start_wall` is written from the back-filled first frame
    (elapsed 0) once its run is confirmed, under the meta lock as today.
  - Without a boot id (macOS): no `clock.csv` is written; behavior as
    today.
  - Marker of the current boot → confirmed without calling timedatectl;
    marker of another boot → ignored; NTPSynchronized=yes → marker written.
  - A failed write of `clock.csv` or the marker never stops capturing; it
    is reported like the start_wall error today.
  - L8, L9 in the spec name the back-filling and the per-boot
    confirmation; data-format has the marker.
- Tests: with the fake `Machine`: restart within a boot then
  confirmation fills both runs; reboot (new boot id) before confirmation
  leaves frames unconfirmed; fallback path writes a run line;
  `start_wall` back-filled; marker rules.
- Mechanical: no

### Step 2.3: The catalog shows back-filled times

- Goal: player and web see back-filled frames as confirmed, live.
- Files: `core/scenes/catalog.py` (read `clock.csv` with its own
  signature in `reload_if_changed`; apply `backfill` to new lines and,
  when `clock.csv` changed, to all frames, then recompute `since_start`
  as on a `start_wall` change), `tests/test_scenes.py`.
- Interfaces: takes `backfill` from 2.1; the web scene list
  (`web/scenes.py` `first_wall_confirmed`, `last_wall_confirmed`) gets
  back-filled values without change.
- Acceptance criteria:
  - A `confirmed` line appended while the player runs turns earlier frames
    confirmed within one refresh; their label shows the clock time and
    the day from midnight (milestone 1).
  - Appending frame lines stays incremental (no full re-read of
    `frames.csv`) when `clock.csv` did not change.
  - A scene without `clock.csv` loads as today.
- Tests: the rules above.
- Mechanical: no

### Step 2.4: End-to-end check of a festival day

- Goal: one test that runs recorder and catalog together over a scripted
  day: boot unconfirmed, frames, recorder restart, frames, confirmation,
  frames; and a reboot afterwards without confirmation.
- Files: `tests/test_live.py` or `tests/test_simulation.py`, whichever
  already drives recorder and catalog together.
- Acceptance criteria: after the confirmation every frame of that boot
  shows the correct clock time (to the second) and calendar day; frames of
  the later unconfirmed boot show only the day, never smaller than before.
- Mechanical: no

## Milestone 3: Phone time (branch `zm/time-3-phone`, on `zm/time-2-backfill`)

The web interface sets the Pi's clock. High risk: it changes the system
clock. Its last step needs the Pi and stays with the user.
Review units: step 3.1 alone; steps 3.2 and 3.3 together.

### Step 3.1: `POST /api/system/clock`

- Goal: the backend takes a phone time by decision 4 and confirms the
  clock for this boot.
- Files: `web/system.py` (or a new `web/clock.py` router, following how
  `system.py` injects its side effects), `core/clock.py` (setter
  `set_system_clock(unix_s)` with `time.clock_settime(CLOCK_REALTIME, …)`;
  injected in tests), `tests/test_web_system.py` or a new
  `tests/test_web_clock.py`, `web/openapi.json` and the API client via
  `./tool.sh web-build`, `docs/web-contract.md`.
- Interfaces: takes the marker and `clock_confirmed()` from 2.2; gives
  3.2 the endpoint.
- Acceptance criteria:
  - Body `{ "unix_ms": <int> }`. Response says whether the clock was set
    and why not: `already_confirmed`, `implausible` (phone time before
    2026-01-01T00:00:00Z; no check against the Pi's clock),
    `not_supported` (no boot id, e.g. macOS),
    `failed` (setter error, logged with the errno).
  - Set only while not confirmed in this boot; on success the marker is
    written with source `phone` and the next recorder clock check counts
    as confirmed.
  - A request with a non-integer or negative value → 422.
  - The setter is never called in tests; no test touches the real clock.
  - web-contract describes the endpoint, the floor and that no login
    protects it beyond the WLAN password.
- Tests: one table over (marker of this boot?, phone time vs the floor,
  setter ok/fails, boot id present?) → response and side effects.
- Mechanical: no

### Step 3.2: The frontend sends the phone's time

- Goal: opening the web interface sends `Date.now()` once per page load.
- Files: `web/src/app/` (where the app starts, e.g. `Layout.tsx` or
  `main.tsx`), a small module with its vitest test, rebuilt `static/`.
- Acceptance criteria: one request per page load, sent without waiting for
  anything else; a failure is silent (console only) and blocks nothing;
  no visible UI except, if it fits the System page's existing status
  rows, one line saying the clock was taken from the phone.
- Tests: the request is sent once with the current time; a failed request
  throws nothing.
- Mechanical: no

### Step 3.3: Unit, spec, Pi checklist

- Goal: the deployed web service may set the clock; docs say how to check.
- Files: `deploy/zeitmaschine-web.service`
  (`AmbientCapabilities=CAP_NET_BIND_SERVICE CAP_SYS_TIME`, with a comment
  why), `zm` only if units are not re-rendered on update (check how `zm
  update` installs units), `docs/interaction.md` L9 (confirmed by network
  time or by the phone, until the next reboot) and E6 if its clock line
  changes meaning, `docs/pi-checklist.md` (the checks of step 3.4),
  `docs/operations.md` (a line for the festival team: open the web
  interface once after every power cut).
- Acceptance criteria: the unit grants exactly the two capabilities;
  tests that render or check units (`tests/test_zm.py`) pass; the
  checklist has the commands of 3.4.
- Mechanical: no

### Step 3.4: On the Pi (user)

Not run by the orchestrator. The user, after merging and `zm update`:
- `systemctl show zeitmaschine-web -p AmbientCapabilities` lists
  `cap_sys_time`.
- Hotspot mode, no internet: reboot, record a few minutes, then open the
  web interface on a phone: `date` on the Pi matches the phone,
  `<data_dir>/clock-confirmed.json` has the current boot id and source
  `phone`, the scene's `clock.csv` has a `confirmed` line, and the player
  shows clock times for the frames recorded before the phone connected.
- `sudo systemctl restart zeitmaschine-recorder` before confirming in
  another boot: both runs get filled after the phone connects.

## Not in scope

- An RTC module (hardware; the I²C pins are taken by buttons).
- Back-filling across a reboot: the monotonic clock restarts, the
  downtime is unknown.
- Back-filling the frames of a scene that was live earlier in the same
  boot but is no longer live when the clock is confirmed (rare; the
  recorder only watches the live scene).
- A per-scene choice between clock time and elapsed time.

## Open points for the user

- Merge the three milestone branches into `zm/5-service` (stacked, in
  order) and run step 3.4 on the Pi.
- Tell the festival team: after a power cut, open the web interface once.
