# Zeitmaschine data format

The on-disk contract between the player, the recorder and the migrations.
`src/zeitmaschine/core/scenes/` is the only code that reads or writes it;
use its writers instead of writing files by hand. Format version: **1**.

The data must survive power cuts and code updates, so the format is plain
text, append-only where it grows, and tolerant of a half-written last line.

## Layout

```
<data_dir>/                 default ~/zeitmaschine-data, outside the code
  VERSION                   format version, one integer: 1
  recorder-status.json      what the recorder does now
  clock-confirmed.json      the clock is confirmed until the next reboot
  preview-request           touched to ask the recorder for a preview
  preview.jpg               the latest preview frame
  player.json               the player's settings from the phone
  update-status.json        zm update's state, for the service screen
  update-shown              which update outcome the service mode opened for
  scenes/
    <slug>/                 one folder per scene; the slug is the scene id
      scene.toml            title and settings
      frames.csv            one line per frame, append-only
      clock.csv             recorder runs and clock confirmations, append-only
      000000.jpg            frames as recorded (<index:06d>.jpg)
      000001.jpg
      ...
    .papierkorb/            the trash: deleted scenes, kept until purged
      <slug>/               a scene folder as above, moved here whole
        .papierkorb.json    where it stood in the list, for a restore
```

## `VERSION`

One integer and a newline. `python -m zeitmaschine migrate [--dry-run]`
(`zm install` and `zm update` call it) reads it, applies the pending
migrations of `src/zeitmaschine/migrations/` in order and writes the new
number after each one, so a failed migration leaves the number of the last
one that succeeded and the next run starts there. A missing `VERSION` is
taken as 1 and written. A number newer than the code knows, or no number,
is refused with a message and a non-zero exit; nothing is migrated.
`--dry-run` lists the steps and writes nothing. Format 1 is current, so
today there is no migration to apply.

**Rule for migrations:** a migration must leave the data readable by the
previous version. `zm update` rolls the code back when an update fails, but
never the data, so the older code must still read what the migration wrote
(see Compatibility). A migration is also idempotent and never modifies or
deletes image data.

## `scene.toml`

```toml
title = "Aufbau der Bühne"
description = "Live von der Kamera am Eingang"
order = 1
live = true
interval_s = 10.0
crop = { left = 0, top = 15, right = 0, bottom = 0 }
start_wall = "2026-07-01T12:00:00+02:00"
```

| Key | Type | Required | Meaning |
| --- | ---- | -------- | ------- |
| `title` | string | yes | Shown on the preview card (S6) |
| `description` | string | no | Short text under the title (S6) |
| `order` | integer | no | Position in the scene list, see Ordering |
| `live` | bool | yes | The recorder captures into this scene (L1) |
| `interval_s` | float | yes | Capture interval in seconds, positive |
| `crop` | inline table | no | Insets in pixels cut off each edge (`left`, `top`, `right`, `bottom`; missing sides are 0) |
| `start_wall` | string or TOML datetime | no | ISO 8601 wall time of the recording start, only when it was confirmed (L9): in `frames.csv`, or back-filled from `clock.csv` |
| `hidden` | bool | no | Hidden in the web interface: not in the player's collection (S11). A hidden live scene is still recorded. Written only as `hidden = true`; a visible scene has no `hidden` key |
| `paused` | bool | no | The live scene is paused (L10): it stays live, but the recorder captures nothing into it. Counts only on the live scene. Written only as `paused = true`; a scene that is not paused has no `paused` key |
| `tempo` | integer | no | How fast the player shows the scene (Z1): every `tempo`-th frame, 1 to 10. Without it the player's default (3) applies |

Integers are accepted for `interval_s`. Unknown keys are ignored. An
optional key with a bad value (wrong type, negative crop inset, a time that
is not a valid date or out of range) is ignored with a warning and the scene
loads without it. A missing or bad required key makes the scene unloadable
(S10).

## `frames.csv`

```
index,file,elapsed_s,wall,wall_confirmed,gap_before
0,000000.jpg,0.0,2026-07-01T12:00:00+02:00,1,0
1,000001.jpg,10.0,2026-07-01T12:00:10+02:00,1,0
2,000002.jpg,3610.0,,0,1
```

UTF-8, CSV as Python's `csv` module writes it, lines end in `\n`. The first
line is the header; then one line per frame, in recording order.

| Column | Content |
| ------ | ------- |
| `index` | Integer, the number in the JPEG's file name. Increases along the file, but may skip numbers: `import-legacy` keeps the old image numbers |
| `file` | File name of the JPEG inside the scene folder (a plain name, no path) |
| `elapsed_s` | Seconds since the recording start (float), empty when unknown. Never decreases within a scene (L8) |
| `wall` | Wall time of the capture, ISO 8601 with the local UTC offset, empty when unknown |
| `wall_confirmed` | `1` if the clock was confirmed (`clock-confirmed.json`) when the frame was taken, else `0`. Only confirmed wall times are shown (L9, O6) |
| `gap_before` | `1` if frames are missing before this one: the recorder restarted, or more than two intervals passed since the last frame of the same run (L8), else `0` |

A frame's index for the player is its position among the loaded lines, not
the `index` column.

## `clock.csv`

```
kind,boot_id,mono_s,index,elapsed_s,wall
run,6f1c…,812.4,120,86412.0,
confirmed,6f1c…,9301.2,,,2026-07-03T14:02:11+02:00
```

Optional, next to `frames.csv`; written by the recorder
(`core/scenes/clock_file.py`). It gives frames taken while the clock was
not confirmed their real time once the clock is confirmed later in the
same boot (back-filling, L9). UTF-8, CSV as Python's `csv` module writes
it, lines end in `\n`; the first line is the header, then one line per
event in the order they happened. A field a kind does not use is empty.

| Column | Content |
| ------ | ------- |
| `kind` | `run` or `confirmed` |
| `boot_id` | The boot the line belongs to (`/proc/sys/kernel/random/boot_id`), never empty |
| `mono_s` | Monotonic clock in seconds (float). It runs on across recorder restarts and restarts at boot, so values compare only within one boot |
| `index` | `run` only: the `index` column of the run's first frame |
| `elapsed_s` | `run` only: the `elapsed_s` of the run's first frame |
| `wall` | `confirmed` only: ISO 8601 wall time with its UTC offset |

- `run`: the first frame of a recorder run: the first frame after the
  recorder took up the scene, and any frame whose `elapsed_s` does not
  follow the monotonic clock from the previous frame. `mono_s` is that
  frame's monotonic time. Within a run a frame's monotonic time is
  `frame_mono = run.mono_s + (frame.elapsed_s − run.elapsed_s)`.
- `confirmed`: once per boot and scene, as soon as the clock is confirmed
  while the scene has a `run` line of this boot and no `confirmed` line of
  this boot yet: `mono_s` and `wall` read together on a confirmed clock.
  The recorder learns at take-up which lines of this boot the file has,
  so a restart in the same boot writes no second one, unless the file
  could not be read then and counted as empty; readers use the first.
- A `run` line is appended before its frame's line. If that fails, the
  frame is written anyway and the line is appended before a later frame
  line; written late it still anchors its frames, as frames are assigned
  by `index`, not by line order. A line with a value the reader would
  skip is dropped instead, and its frames count to the run before. A
  failed append never stops capturing.
- Without a boot id (macOS) the recorder writes no `clock.csv`.
- A frame belongs to the run with the greatest `index` not above its own;
  of `run` lines with equal `index` the later one counts.
- A frame with `wall_confirmed` 0 and a known `elapsed_s` whose run's boot
  has a `confirmed` line (the first one, if there are several) gets
  `wall = confirmed.wall − (confirmed.mono_s − frame_mono)`, in the UTC
  offset of the `confirmed` line, and counts as confirmed. Frames without
  a run, of a boot never confirmed, or confirmed in `frames.csv` already
  stay as they are; so does a frame whose result is out of range.
  `frames.csv` is never rewritten: back-filling is applied when reading
  (`backfill()`).

## Write order

All writes go through `core/scenes/`:

- `scene.toml` and `VERSION` are replaced atomically: write a uniquely
  named temp file in the same folder, flush, fsync, rename over the target,
  fsync the folder.
- `frames.csv` is created once and never rewritten: the header goes into a
  temp file in the scene folder (flush, fsync), which is then hard-linked
  as `frames.csv`, so it never appears without its whole header and never
  replaces an existing file; then the folder is fsynced. So the data folder
  must be on a POSIX file system with hard links, such as ext4 on the SD
  card (the default); FAT and exFAT have none, and `create_frames_file()`
  then fails with a `SceneError` that says so.
- A frame line is appended, flushed and fsynced. If the file does not end in
  a newline (a line cut by a power cut), the writer ends that line first, so
  the new line stays whole. If the file is empty (left so by an older
  writer), the header is written first. A file name that is not a plain
  name, or contains a newline, is refused.
- `clock.csv` is created like `frames.csv` (header in a temp file,
  hard-linked, folder fsynced) by the first line written to it; a link
  that fails because the file exists already just means appending to it.
  Its lines are appended like frame lines: flushed, fsynced, a cut last
  line ended first. The `run` line is appended before the frame line, so
  a power cut never leaves a frame without its run; one whose append
  failed is written before a later frame line (see `clock.csv`). A value
  the reader would skip is refused before anything is written.
- The recorder (step 3.2) writes each JPEG first: temp file, fsync, rename;
  only then appends its line. So a line never points to a missing or
  half-written JPEG, and a JPEG without a line is an orphan that is ignored.
- The recorder takes the index of a new frame from `next_index()`, never
  from the frames the reader shows: a power cut can leave a complete last
  line without its newline, which the reader does not see, and its JPEG
  then looks like an orphan. `next_index()` counts that line and every
  `<index>.jpg` in the folder; an index above 999999999 is taken as
  corrupt and ignored with a warning, so it cannot make every later file
  name longer. The recorder must never rename over an existing file.
- Every read-modify-write of a `scene.toml` holds the lock file
  `<data_dir>/.meta.lock` (`flock`) and reads the file again inside it, so
  the recorder and the web service, separate processes, never write back
  an old copy over each other's change. The writers in `core/scenes/edit.py`
  and `recorder/recorder.py`:

  | Writer | Caller | Writes |
  | ------ | ------ | ------ |
  | `new_scene()` | `scene new`, service menu, web | a new scene with `title`, `interval_s` and an optional `description`, never `paused`; ends the recording as `end_live()` does, then `live = true` on the new scene (L1) |
  | `end_live()` | `new_scene()`, `stop_live()` | `live = false` and no `paused` on every live scene; on the one that was recording (see One live scene) the fields of the ending, and `order` = 1, the other scenes 2, 3, … (L11, see below). How a recording ends |
  | `stop_live()` | web | `end_live()` with an optional `title` (not empty), `description` and `hidden` for the scene that was recording; returns that scene. With `scene`, nothing is written if another scene is recording |
  | `pause_live()` | web | `paused = true`, or no `paused` key, on the recording scene only; nothing if it already is so |
  | recorder `start_wall` | recorder | `start_wall`, once, from the first frame once it is confirmed or back-filled; keeps every other key, `paused` included |
  | `update_scene_meta()` | web | `title` (not empty), `description`, `order`, `hidden`, `interval_s` (1 s … 86400 s), `live` only to `false`, as a plain field: no placement, `paused` not cleared, and no web route offers it; any other key is refused |
  | `set_scene_order()` | web | `order` = 1, 2, … for the given ids, which must name each scene the catalog lists, hidden ones included, exactly once |
  | `retime_live()` | web | `interval_s` of the recording scene, paused or not |

  Going live only happens through `new_scene()`, which stops the others
  first. Each writer takes the lock once for its whole change: the ending
  and the placement of `end_live()` run inside the lock of `new_scene()`
  or `stop_live()`. Both list the scenes for the placement before taking
  the lock, from the catalog or from `scene.toml` and the first frame of
  each scene. Under the lock `end_live()` numbers the listed scenes by
  their `order` as it reads them then, ties and scenes without one in
  list order, so a reorder after the listing is kept; a scene with frames
  that the listing lacks comes after them. It first writes the numbers
  that fall (a scene without `order` counts as falling) from the first
  to the last, then those that grow from the last to the first, then
  ends the recording scene with `order` = 1 last: a crash midway leaves
  that scene live (a `new_scene()` cut short goes on recording into it),
  and since the old orders rise along the listed scenes, every state in
  between shows them in the same order. Numbering is best effort: a
  scene that cannot be read or written (gone, read-only) keeps its
  `order`, with a warning, and the ending goes on. Switching off another
  live scene is not: if that write fails, the ending stops, the
  recording goes on unchanged, `new_scene()` removes the folder it just
  made, and the web answers with its German 500.
- `scene import-frames` (step 3.4) writes a scene that is not live from a
  folder of stills in the same order, except that each JPEG is hard-linked
  from its source straight under its final name (copied through a temp
  file only where the link fails). Such a frame shares its inode with the
  source, so no writer may ever open a frame file for writing again; the
  recorder only creates new files under new indices. Its lines have
  `elapsed_s` = the still's position among the folder's JPEG names ×
  `interval_s`, an empty `wall` and `wall_confirmed` 0.

- `import-legacy` (step 4.2, below) writes in the same order as `scene
  import-frames`, with the old image number as the index. It never writes
  over an existing frame file: one left by an interrupted run (a JPEG
  without its line) is kept if it holds the source's bytes.
- Both imports first end a last line that lacks its newline, so the frame
  of a complete line that lost only its newline is not imported twice.

## Reading and tolerance

- A last line without a newline is not read; it is picked up once the
  writer completes it. A complete line that does not parse, or whose wall
  time is out of range, is skipped with a log line. Neither raises.
- A line whose JPEG does not exist is dropped when the scene is loaded; the
  count is logged. The loader reads `frames.csv` first and then lists the
  folder once (instead of a stat per frame), so a frame appended in between
  still finds its JPEG.
- The live scene is followed with a cheap stat of `frames.csv` and
  `scene.toml`: when `frames.csv` only grew and the last line read still
  sits where reading stopped, only the bytes after it are read; otherwise
  (shrunk, replaced, rewritten in place) it is read again in full.
- A scene folder that cannot be loaded (missing or invalid `scene.toml`,
  `frames.csv` header without the six columns) is skipped with a log line;
  the other scenes load as usual (S10). Folders whose name starts with a
  dot are not scenes. If `scenes/` cannot be listed, the scenes loaded so
  far stay and a warning is logged.
- A scene without any readable frame is left out (S10), except the live
  scene: it is listed with 0 frames and the player skips it until frames
  arrive (L7).
- `clock.csv` is read as a whole. A missing file means no lines. A last
  line without its newline, and a complete line that does not parse (wrong
  field count, an unknown `kind`, an empty `boot_id`, a `mono_s` or
  `elapsed_s` that is no finite number, an `index` that is no integer of
  0 or more, a `wall` that does not parse, is out of range or does not
  end in a full `±HH:MM` offset, as a line cut inside it may), are
  skipped with one log line each. A header that lacks one of the six
  columns skips the whole file, logged once. Unknown columns are
  ignored. None of this raises; only a file that exists but cannot be
  read does, as with `frames.csv`.
- Time since the recording start (the day in O6, the duration in S6): when
  a frame's `wall` is confirmed and the scene has a `start_wall`, it is
  `wall` − `start_wall`, else `elapsed_s`. After a restart with an
  unconfirmed clock `elapsed_s` lags behind (L8).

## Ordering

The scene list is sorted by (L1):

1. the live scene first;
2. `order`, ascending; scenes without `order` after those with one;
3. start time: `start_wall`, else the wall time of the first frame; scenes
   without either after those with one;
4. the slug.

Ordering and the choice of the live scene below use wall times whether
they are confirmed or not; which times are shown is decided elsewhere (L9,
O6).

## One live scene

At most one scene is live (L1). If several have `live = true`, the one
whose `frames.csv` changed last stays live (a missing `frames.csv` counts as
oldest); of equal times, the slug first in order. Recorder and player choose
alike. The others are treated as not live, and a warning is logged. A live
scene without `frames.csv` gets one from the recorder.

## Trash (`scenes/.papierkorb/`)

Deleting a scene in the web interface moves its folder into
`scenes/.papierkorb/` with one `rename()` on the same file system, under
`.meta.lock`: it is a scene or in the trash, never half of each. The dot
keeps every reader of `scenes/` from seeing it (catalog, recorder, player,
`catalog_order`, the service mode's titles), so a trashed scene is out of
the list and the show and needs no flag. `core/scenes/trash.py` is the
only code that moves folders in and out.

- A scene flagged `live = true` is never moved there (L1): the check and
  the rename run under the meta lock, and only `new_scene()`, under the
  same lock, makes a scene live. The recorder picks its scene from the
  flags each tick without the lock; a scene ended and trashed between that
  pick and the write loses that one frame (the write fails, the next tick
  goes on), and its folder is never created again. A delete frees the
  slug: a new scene may take it before the recorder's next tick, so the
  recorder tells scenes apart by slug and folder inode, and takes the new
  one up from frame 0.
- The folder keeps its name, or gets `-2`, `-3`, … if the trash holds one
  by that name. Its mtime is set to the time of the delete; the trash list
  shows the scene deleted last first. `scene.toml` stays as it is, `order`
  and `hidden` included.
- `.papierkorb.json` in the trashed folder: `{"id": "<slug>", "after":
  [...], "seq": n}`. `id` is the slug the scene had. `seq` is one more
  than the highest in the trash at the delete: it tells which scene was
  deleted after which, as the mtime cannot on a Pi whose clock went back
  after a power cut. `after` lists the scenes above
  it, nearest first, then `null` for the top: above it in the list as it
  would be with every trashed scene back in its place (L1). While the
  trash holds a scene of some slug, that slug in `after` names the
  trashed one, not a listed scene that took the slug meanwhile. Written
  before the move, best effort; removed once the restore has moved the
  folder back.
- Restore moves the folder back under its old slug from `id`, or the
  next free one with `-2`, `-3`, … if a scene took it meanwhile (then
  the `after` lists in the trash name it so; their folders keep their
  mtime). It goes right below the nearest listed scene above it in the
  list as it would be with every trashed scene back, itself included, or
  to the top, right below the recording scene, which stays first. So
  scenes deleted in any order come back in their old one, whichever is
  restored first, and around scenes new meanwhile. The scenes are then
  numbered 1, 2, … as a reorder numbers them. Two cases are left open,
  where nothing is lost but the order may differ: a scene recorded under
  the slug of one still in the trash can put that one's neighbours out
  of their old order, and a recording that ran between two deletes may
  end up on either side of scenes restored later, depending on which is
  restored first. Without a usable `.papierkorb.json`
  it keeps its old `order`, and a scene holding that number moves down
  with every later one. A trashed scene flagged live by hand comes back
  with `live = false`. One whose `scene.toml` is unusable stays in the trash: the
  catalog would skip it (S10), so it would be in no list.
- Purge renames the folder to `.weg-<random>` in the trash, under the
  lock, and then removes it without the lock. A purge cut short (power
  cut) leaves a `.weg-*` folder that no list shows; the web service
  removes such folders when it starts, and so does the next purge.
  Emptying the trash purges the ids the phone confirmed, not a scene
  deleted meanwhile.
- A trashed scene still takes its space on the SD card. Free space and the
  forecast on the status page count it as used until it is purged; the
  trash list shows each scene's size and the total.

## `recorder-status.json`

The recorder (step 3.2) keeps `<data_dir>/recorder-status.json` up to date
for the service screen (E6) and the live check (L6). It is replaced
atomically (temp file, rename) whenever its content changes, and at least
every 60 s unchanged, but not fsynced: it describes the moment, and the
recorder writes it anew after a restart. So after a power cut it can also
be empty or not valid JSON; readers must treat that like a missing file.
Readers must expect it missing, stale or from an older recorder, and
ignore unknown keys. Only a clean exit writes `stopped`; after a crash or
a hang the last state stays. So the service screen takes a file whose
mtime is more than 180 s (three rewrites) behind the system clock as
stale and says the recorder does not report; both sides are the one
system clock, so it need not be confirmed.

```json
{
  "state": "recording",
  "live_scene": "aufbau-der-buehne",
  "interval_s": 30.0,
  "last_capture_wall": "2026-07-01T12:00:30+02:00",
  "last_capture_wall_confirmed": true,
  "last_capture_index": 1,
  "last_error": "camera: camera 0 did not open (v4l2)",
  "last_error_wall": "2026-07-01T11:58:02+02:00",
  "free_disk_mb": 41230,
  "clock_confirmed": true,
  "camera_backend": "v4l2",
  "camera_width": 1920,
  "camera_height": 1080,
  "preview_active": false,
  "preview_index": 0
}
```

| Key | Content |
| --- | ------- |
| `state` | `recording`, `paused` (the live scene is paused, L10; set at the first tick that sees it; the first tick after the resume gives back the state from before the pause), `no_live_scene`, `disk_low` (free space below `[recorder] min_free_mb`), `disk_error` (free space could not be read; retried each interval), `camera_error` (retried with backoff up to 60 s), `write_error`, `error` (an unforeseen error, logged with its traceback; retried after 1, 2, 4 s, then every 5 s), `stopped` (the service ended); `null` before the first step |
| `live_scene` | Slug of the scene the recorder captures into, `null` without one |
| `interval_s` | That scene's capture interval; one below 1 s is raised to 1 s, one above 86400 s (a day) lowered to 86400 s |
| `last_capture_wall` | System clock at the last stored frame, ISO 8601 with offset; trustworthy only with `last_capture_wall_confirmed` (L9) |
| `last_capture_wall_confirmed` | Whether network time confirmed that clock |
| `last_capture_index` | `index` of the last stored frame; changes with every frame, so a reader can time the age of the newest frame on its own monotonic clock, without trusting either wall clock |
| `last_error`, `last_error_wall` | Text and wall time of the latest problem; kept after it is resolved |
| `free_disk_mb` | Free space on the data file system at the last check, in MiB |
| `clock_confirmed` | Whether the system clock is confirmed in this boot (`clock-confirmed.json`, else network time now); asked at each capture and at least every 10 s besides, with or without captures |
| `camera_backend`, `camera_width`, `camera_height` | OpenCV backend (`v4l2`, `avfoundation`) and the resolution the camera delivers |
| `preview_active` | Whether the recorder is writing previews, as of its last tick: `preview-request` was then less than 10 s from the system clock (see below). It follows a new or lapsed request only at the next tick, up to about 5 s later; `false` from the start |
| `preview_index` | Counts the preview frames written since the recorder started, from 0; a reader that sees it change knows `preview.jpg` is new |

Values not known yet are `null`.

While the live scene is paused (L10) the recorder captures nothing, but
keeps its run, its monotonic clock and the time of the last frame; it
looks at `scene.toml` at every tick, at most 5 s apart. The schedule
stays: after a pause shorter than the time left to the next capture,
that capture comes when it was due anyway, so pausing never brings a
frame forward. After a longer pause it is overdue, and the first tick
after the resume captures, within about 5 s; the next one comes an
interval after it: no captures are made up. That
frame's `elapsed_s` grows by the real time of the pause, and its
`gap_before` is `1` when more than two intervals passed since the last
frame, by the rule for frames of the same run. A pause across a restart
of the recorder follows the rules for a restart. Previews are still
served.

The three `last_capture_*` keys describe a frame of `live_scene`: they are
`null` again whenever the recorder takes up another live scene, until its
first frame there.

The player takes the live scene as live (L6) while its newest frame is
younger than `live_frisch_intervalle` × the scene's `interval_s`, bounded
to 1 s … 86400 s as the recorder bounds it. It times that age on its own
monotonic clock from when it first sees the scene's frame count grow or
`last_capture_index` change (counted only while `live_scene` names the
scene); until then it takes the system time minus the mtime of
`frames.csv`.

## `clock-confirmed.json`

```json
{
  "boot_id": "6f1c2e4a-…",
  "source": "ntp",
  "wall": "2026-07-03T14:02:11+02:00"
}
```

Says that the system clock was confirmed in the boot named by `boot_id`
(`/proc/sys/kernel/random/boot_id`): `source` `ntp` when network time
confirmed it (`timedatectl show -p NTPSynchronized` answered `yes`),
`phone` when the web service set it from a phone, or `rtc` when it agreed
within 2 s with a battery clock (`/sys/class/rtc/rtc0/since_epoch`) whose
time is not before 2026; a later phone or, when one asks, network time
replaces `rtc`; `wall` is the system
clock then, ISO 8601 with its UTC offset. Written by `core/clock.py`,
replaced atomically (temp file, fsync, rename, folder fsync).

The confirmation holds until the next reboot: while the file names the
current boot, the clock counts as confirmed without asking systemd,
because NTPSynchronized can drop hours after the last sync without
network although the clock stays good to seconds. A reboot may lose the
clock, and the boot id changes with it, so a file of another boot is
ignored and replaced at the next confirmation. Without a boot id (macOS)
the file is neither read nor written. A file that is missing, not JSON
or lacks a usable field reads as no confirmation; a failed write is
logged and shown as `last_error` in `recorder-status.json`, and the clock
counts as confirmed anyway; the next check writes it again. Older
versions ignore the file.

## `preview-request` and `preview.jpg`

Only the recorder opens the camera, so it also makes the live picture for
aiming the camera. A reader (the web service) asks for it by touching
`<data_dir>/preview-request`; its content does not matter. While the
file's mtime is less than 10 s from the system clock (either way, so a
clock set back does not keep the camera busy), the recorder replaces
`<data_dir>/preview.jpg` about once a second: the camera frame scaled to
at most 960 px on its long side (never enlarged), JPEG quality 70. It is
replaced atomically (temp file, rename) but not fsynced, like the status
file. Without a live scene the recorder opens the camera for the preview
and closes it again once the request is older than 10 s.

A preview frame never goes into a scene and never moves a capture; a
camera error during a preview counts as a `camera_error`, retried with a
backoff of its own on the same steps. The next good preview frame gives
back the state the error replaced (`recording`, `disk_low`,
`no_live_scene` ...) unless a capture or disk check set a newer one
meanwhile; without a live scene a request that lapses does so too. Both
files may be missing; `preview.jpg` may be old, so readers go by
`preview_active` and `preview_index` in the status file.

## `player.json`

Written by the web service when the player is set on the phone, read by
the player at start and then every 2 s. One JSON object: `preview_s`, the
seconds the title card shows before a scene plays (S6), 0 to 10, 0 for no
card, `null` to hold it until a time button is pressed (in attract mode
it then shows for `[params] vorschau_dauer`); `overlay`, one key per overlay element (O10), each `"always"`,
`"on_press"` or `"never"`; `service_ring`, `true` or `false`, whether
holding |◀ and ▶| shows the ring until the service mode opens (E6);
`rotation`, the clockwise degrees (0, 90, 180 or 270) the picture is
turned onto the screen, for a screen mounted turned; `frame_rotation`,
the clockwise degrees the camera's frames are turned upright, for a
camera mounted turned. The frames stay as recorded: the player turns
them when it shows them, the web service turns the camera preview and
the scene thumbnails alike (`turn=` on both URLs), so all three agree.
The player takes up both within about 2 s, without a restart:

```json
{
  "preview_s": 3.0,
  "overlay": {
    "title": "never",
    "symbol": "on_press",
    "progress_bar": "on_press",
    "day": "on_press",
    "hours": "on_press",
    "minutes": "on_press"
  },
  "service_ring": true,
  "rotation": 0,
  "frame_rotation": 0
}
```

A missing key takes its default, as does the whole file when it is
missing: `preview_s` then follows `[params] vorschau_dauer`,
`progress_bar` follows `[display] progress_bar`, and `rotation` and
`frame_rotation` follow `[display] rotation` and `frame_rotation` of
`config.toml`. Once the phone saved them, the file's values count, not
`config.toml`'s. Minutes never show more than hours: a higher `minutes`
counts as `hours`. A file that is no JSON object, or holds an unknown key
or a bad value, counts as missing; the player logs it once. Replaced
atomically (temp file, fsync, rename). „Auf Standard zurücksetzen“ goes
back to the defaults but keeps `rotation` and `frame_rotation`, which
describe how the device is built: the file then holds only those two, or
is deleted if it held neither.

## `update-status.json`

Written by `zm update` at each step (the service mode's „Update“ and
`./zm update` by hand), read by the player's service screen, which shows
it as „Letzte Aktion: Update: …“ for an hour. Replaced whole through a
rename. One flat JSON object of strings: `state` is `running` (with
`step` `fetch`, `install`, `restart` or `check`), `current` (already on
origin's `main`), `done`, `refused` (nothing changed) or `failed`.
`commit` is the short commit reached, or gone back to after a failure.
`install` is `yes` if `./zm install` is due. `code` is one word for why
it was refused or failed (the screen shows a German text for it), `reason`
zm's English sentence. `back` after a failure: `yes` if the automatic
rollback worked, `unchanged` if nothing had changed yet, `no` if going back
failed too (then `failed` says what). `boot` is the boot id
(`/proc/sys/kernel/random/boot_id`) and `uptime` the seconds since boot
when it was written: the Pi's clock may jump when NTP sets it, so the age
comes from the uptime within one boot. A state from an earlier boot shows
only as „Update abgebrochen“, if it was still `running` (a power cut:
stopped by a reboot, zm goes back and writes `failed` first, which then
does not show). `by` is
`service-mode` when the service mode started the update.

```json
{"state": "done", "commit": "1fef9e4", "install": "no",
 "boot": "4b1c…", "uptime": "812.43", "by": "service-mode"}
```

## `update-shown`

Written by the player: the key (boot id and mtime) of the update outcome
the service mode opened by itself for, so a player restart does not open it
again. Plain text, one line; deleted or missing does no harm.

## Compatibility

- A `VERSION` that is missing, not a number or not 1 is logged as a warning
  and the data is loaded anyway.
- **Rule for future format changes:** data written by version N must stay
  readable by the player of version N−1, because a code rollback does not
  roll back data migrations. So a change may add keys to `scene.toml` and
  add columns to `frames.csv` (readers find columns by header name and
  ignore unknown keys and columns), but must not rename, remove or change
  the meaning of existing ones.
- `scenes/.papierkorb/` and `.papierkorb.json` are additions in that
  sense: a version without the trash skips them like any dot folder or
  dot file, so a rollback shows no trashed scene. They keep their space
  until a version with the trash purges them, or they are moved back to
  `scenes/` by hand (`.papierkorb.json` may stay; nothing reads it there).
- `clock.csv` is a new file: a player rolled back to before it ignores it
  (it lists only the scene folders in `scenes/` and, inside a scene, looks
  only for the files `frames.csv` names) and shows the frames as
  `frames.csv` holds them, back-filled ones unconfirmed. `frames.csv` is
  unchanged by it.
- `player.json` breaks that rule: its readers refuse unknown keys. A
  version that knows `rotation` and `frame_rotation` writes them with
  every change from the phone, and a player rolled back to before them
  counts the whole file as missing (logged): title card, overlay and
  service ring are at their defaults, the screen at `config.toml`'s
  rotation, until the phone saves them again.

## Legacy import (`import-legacy`)

`python -m zeitmaschine import-legacy [PATH] [--dry-run] [--data-dir D]`
(`zm import-legacy` passes it through) brings the old installation's
recordings into this format. PATH is the old `projects/` folder, by default
`~/TimelapseRecorder/projects`; from a USB stick, for example
`/media/xstage/<STICK>/projects`. It is not a migration: it runs whenever
called, so frames on a stick can be imported after `zm install`.

- The old layout is `projects/<name>/image_<n>.jpg`, n counted from 0
  without leading zeros. Each project folder becomes the scene of
  `slugify(<name>)`, titled `<name>`, not live; no other scene's `live`
  changes. A project without a readable frame gets no scene.
- Each frame `image_<n>.jpg` becomes `<n:06d>.jpg` with `index` n,
  hard-linked or, where no link can be made (another file system, a
  read-only stick), copied. The sources are only read. A hard-linked frame
  is the same file as its source: if the old recorder still runs and
  rewrites an image number in place, the imported frame changes too, so
  stop the old recorder before importing, or import again after.
- Re-runnable: a run imports the numbers above the scene's highest index,
  so new frames of a project are appended and a second run on the same
  source changes nothing. Frames that were skipped as unreadable are not
  retried once a later frame is in.
- A scene of that slug is only continued if it is not live, has the
  legacy crop, and its newest frame whose source is still there is the
  project's image of the same number (same inode or bytes). Sources
  deleted or rewritten since are passed over. If no source of any of its
  frames is left, it is continued if its title is the folder name and the
  folder's lowest number above its highest index follows that index
  directly, or there is none; a scene without a frame yet, if its title is
  the folder name. Otherwise, and for a project whose folder cannot be
  read, or whose slug an earlier project of the same run has or gets a
  scene under, the project is refused with a log line and the exit code is
  1; the other projects are imported.
- `elapsed_s` comes from the old pixel stamp: four 15 px squares down the
  left edge (days, hours as v × 10 + 4; minutes, seconds as v × 4 + 2), the
  last three repeated along the top edge. A frame whose squares hold no
  such values, or whose repeated squares differ, has no readable stamp
  (frames from before 2024-02-27 had another one) and is skipped; each
  project logs how many. The old Pi's numpy wrapped days × 10 + 4 at 256
  from day 26 on; adding the multiple of 256 that makes it end in 4
  recovers days 0 to 127, and from day 128 on the days read wrong. Where
  the stamp steps back (the old Pi's clock was set back after a power
  cut), the frame counts on 1 s from the last one and is marked
  `gap_before`; later frames follow the stamp's steps until it catches up
  (L8). Missing numbers and steps over two intervals are gaps as well.
- `wall` is the file's mtime, `wall_confirmed` 0 (L9). `interval_s` is the
  first step forward among the first five stamps, as the old player
  inferred it, else 30 s.
- `crop = { left = 16, top = 16, right = 0, bottom = 0 }`: the 15 px stamp
  plus its JPEG artefacts, which reach the next 16 px block boundary.
- Missing or unreadable frames are skipped and logged; the rest is
  imported. `--dry-run` writes nothing (no `VERSION`, no scene folder) and
  prints per project: new or existing scene, frames to import, frames
  skipped.

## Demo data

`poetry run python tools/make_demo_scenes.py <data_dir>` writes `VERSION`
and three generated scenes (live, long, short) with the three kinds of time
info. It refuses to write into a `scenes/` folder that is not empty.
