# Contract between the player side (zm/5-service) and the web interface (zm/5-web)

Stand: agreed by both sides

## Port and URL

The web service listens on port 80; its URL is `http://<pi-address>/`
(`[web]` in `config.toml`: host `0.0.0.0`, port 80). It runs as the
installation's service user with `CAP_NET_BIND_SERVICE`, never as root.

The link shown to people is `http://<host name>.local/`, the same in
hotspot and client mode: the host name's first label in lower case
(`pi.network.local_name`, read at runtime), published by avahi-daemon over
mDNS and, in hotspot mode, also answered by the DNS wildcard below. The
service-mode WLAN view (E8) and the System page (`local_name` in
`GET /api/system`) show it first and the IP address smaller as a fallback.
The WLAN view's QR code „Webinterface öffnen“ encodes the .local link in
client mode (the IP address without a host name) and, in hotspot mode,
the IP address `http://10.42.0.1/`, which needs no name lookup.

## Access

No login and no PIN. The WLAN password is the only protection, in hotspot
and in client mode (E8; user decision).

## Connectivity probes (user decision: answer "online", no popup)

A phone that joins the hotspot sends OS connectivity probes. The web
service owns port 80 and answers GET and HEAD on these paths (case
ignored), whatever the Host header says, with the real server's "online"
answer and `Cache-Control: no-store`, so no sign-in sheet pops up:

- Android: `/generate_204`, `/gen_204`: `204`, empty
- Apple: `/hotspot-detect.html`, `/library/test/success.html`: `200`
  `text/html`, `<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>`
  and a newline
- Windows: `/connecttest.txt`: `Microsoft Connect Test`; `/ncsi.txt`:
  `Microsoft NCSI` (`200 text/plain`, no newline)
- Firefox: `/canonical.html`: the meta refresh to
  `https://support.mozilla.org/kb/captive-portal`; `/success.txt`:
  `success` and a newline

`/redirect`, which Windows opens when it does find a portal, answers `302`
to `http://<local address the request arrived on>/`. Android only reaches
"partial connectivity": its HTTPS probe finds no TLS server on the Pi.
The earlier redirect of every probe (decision 17) made iOS open a sign-in
sheet on every join and Android treat the hotspot as having no internet.

Besides these paths, every page GET or HEAD whose Host is not the web
service's own (its IP literal, `localhost`, or the host name with or
without `.local`) gets a `302` to `http://<local address>/`; under a
foreign Host, `/api` answers `403` to every method. With the hotspot's DNS
wildcard, a phone opening `http://anything/` thus lands on the interface
at the Pi's address.

zm/5-service (step 5.4) sets up, in hotspot mode only, a DNS wildcard that
resolves every name to the Pi's hotspot address, `<host name>.local`
included, for phones that ask unicast DNS instead of mDNS.

## Camera preview

One protocol, the web side's (zm/5-web a776b41): a requester touches
`<data_dir>/preview-request`; while its mtime is younger than 10 s the
recorder replaces `<data_dir>/preview.jpg` atomically about once a second
(≤ 960 px on the long side, JPEG quality 70), also without a live scene,
and reports `preview_active` and `preview_index` in `recorder-status.json`.
Captures are never delayed; preview frames never reach a scene. Any number
of requesters may touch the file: the service-mode view "Kamera ausrichten"
and the web camera page both use it. Names: `PREVIEW_REQUEST_FILE`,
`PREVIEW_FILE` in `core/scenes/format.py`. zm/5-service carries a776b41 by cherry-pick,
after 666769e (below).

## Control of the player

Only through the data folder; the web side never signals the player
process. Through the safe scene-meta writers in `core/scenes/edit.py` (each under
`.meta.lock`, re-reading inside it) it changes `scene.toml`:

- `update_scene_meta`: `title`, `description`, `hidden` (S11),
  `interval_s`, and `live = false` only (the web sends only `title`,
  `description` and `hidden`);
- `set_scene_order`: `order` 1..n over all scenes;
- `stop_live`: ends the recording through `end_live` (L11): `live = false`
  and no `paused` on every live scene; the one that was recording takes
  the optional `title`, `description`, `hidden` and becomes order 1, the
  others 2, 3, …; with `scene` (the web's stop body sends it) it ends
  only that scene and writes nothing if another one is recording (409);
- `retime_live`: `interval_s` of the recording scene;
- `pause_live`: `paused` on the recording scene (L10);
- `new_scene()`: a new live scene (L1), ending the recording as
  `stop_live` does.

The player picks the changes up on its catalog refresh.

Deleting goes through `core/scenes/trash.py`, also under `.meta.lock`: it
moves a scene's folder into `scenes/.papierkorb/` and back, which no
reader of `scenes/` sees (docs/data-format.md, „Trash“). For the player a
deleted scene is one that vanished, a restored one is new.

- `DELETE /api/scenes/{id}`: into the trash; answers `{"id": …}`, its id
  there, for „Rückgängig“. 404 for an id the scene list lacks, 409 for a
  scene flagged live.
- `GET /api/trash`: `{"scenes": […], "size_bytes": …}`, the scene deleted
  last first, each with title, frame count, size on disk, `hidden`,
  `deleted_at` and `thumb_index`; a trashed scene is read in full once,
  then only when its folder changes.
- `POST /api/trash/{id}/restore`: back among the scenes; answers its id
  there: the one it had before the delete, or a new one if a scene took
  that meanwhile.
- `DELETE /api/trash/{id}`: purge, answered once the files are gone;
  `DELETE /api/trash` with `{"ids": […]}`: purge those, the ones the
  phone showed when it asked; others stay. Answers `{"ids": […]}`, those
  that were still in the trash.
- `POST /api/trash/{id}/restore` of a scene whose `scene.toml` is
  unusable fails (500) and leaves it in the trash.
- `GET /api/trash/{id}/frames/{index}/thumb`: as for a scene, for the
  newest frame only, with `Cache-Control: no-cache`, as a purged id may
  come back with other pictures.

The trash is in no event; the phone reads it again after its own changes
and when the scene list changes.

Its settings, `PUT`/`DELETE /api/player`, go to `player.json`, which the
player rereads every 2 s (docs/data-format.md): title card, overlay,
service ring, and `rotation` (screen) and `frame_rotation` (camera
picture), which it applies live, without a restart. The web side shows
frames as the player does: the phone passes `frame_rotation` as `turn=`
to `GET /api/scenes/{id}/frames/{index}/thumb` and
`GET /api/camera/preview.jpg`, which turn the picture clockwise; the
frames on disk stay as recorded. `DELETE` keeps both rotations. `hidden` and the
writers come from zm/5-web step 5.1 (666769e); zm/5-service carries them by
cherry-pick, then a776b41, in that order.

## Power

Shutdown and reboot via `systemctl poweroff|reboot`, allowed by ONE shared
polkit rule file, `deploy/zeitmaschine.rules`, installed by `zm install`.
zm/5-service adds reboot and the network actions to it. zm/5-web's
deployment step (5.8) extends that same file and `zm`, it adds no rule file
of its own. zm/5-web's steps 5.1–5.7 touch neither `zm`, `deploy/` nor
`app.py`, except one entry in `app.py` (now `player/service.py`): the
service screen names the recorder state `paused` (L10, allowed by the
zm/5-service lead). Merge order: zm/5-service first, zm/5-web rebases onto
it.

## System clock

In hotspot mode the Pi has no network time. The phone that opens the web
interface sets its clock, and the battery clock if there is one (L9):
`POST /api/system/clock` with `{"unix_ms": <int>}`, the phone's
`Date.now()`. A value that is not a JSON integer (a bool, float or
string), negative, or from the year 2200 on is a 422 at the field. The
answer is always 200 with `{"set": bool, "reason": ...}`; `reason` says
why not, checked in this order:

- `not_supported`: no boot id (not a Pi, e.g. macOS); nothing set.
- `already_confirmed`: the clock is confirmed in this boot, by a marker
  of this boot (`clock-confirmed.json` with source `ntp` or `phone`) or by systemd's `NTPSynchronized=yes`; nothing set. A phone
  never corrects such a clock until the next reboot. A clock that only
  the battery clock confirmed (source `rtc`) does not count here: the
  first phone still corrects it.
- `implausible`: the phone's time is before 2026-01-01T00:00:00Z;
  nothing set.
- `failed`: the system refused (`clock_settime`, e.g. EPERM without
  `CAP_SYS_TIME`), logged with the errno; nothing confirmed.

Otherwise the web service sets the clock with `clock_settime`, then the
battery clock through `/dev/rtc0` (none: skipped; refused: logged, the
answer stays the same), and writes
the marker of this boot with source `phone`: `{"set": true, "reason":
null}`. The recorder's next clock check counts the clock as confirmed
and back-fills the boot's frames. If the marker cannot be written, the
answer is `{"set": true, "reason": "not_confirmed"}` (logged): the clock
is set but not confirmed, and the next request sets it again.

The first phone in a boot wins: its time is not checked against the
Pi's clock, only against the floor of 2026. With such a check, one wrong
phone ahead would lock out every later phone until network time comes.
Without it, a wrong phone spoils one boot (with a battery clock also the
later ones, until a right phone comes), and a reboot plus a phone
with the right time heals it. Two requests at once are taken one after
the other: once the first has set and confirmed the clock, the second
answers `already_confirmed`.

Like every other change, it needs the page's own header (Access, the
guard in `app.py`), but no login: anyone on the WLAN can set a clock
that is not yet confirmed, within the floor above. The WLAN password is
its only protection.

## Under-voltage and throttling

Both sides read the firmware's flags with `vcgencmd get_throttled`
(`pi.power`; answer e.g. `throttled=0x50005`). Bits 0–3: under-voltage,
ARM frequency capped, throttled, soft temperature limit, now; bits 16–19:
the same since boot. The sysfs file `soc:firmware/get_throttled` is no
source: kernel 6.6 logs a deprecation warning when it is read, 6.12 has
it no longer. Not a Pi or no answer: no flags, never an error.

`GET /api/system` and `GET /api/status` (`system.throttled`) carry them
as `throttled`: an object of eight booleans (`under_voltage`,
`freq_capped`, `throttled`, `soft_temp_limit` and each with
`_occurred` for since boot), or `null`. Only under-voltage is a power
problem: the System page alerts to one now and notes one since boot,
with advice on the power supply, and asks again every 10 s; the service
mode shows it as its first status line, in amber, never dropped (E6).
Throttling now without it is a plain service line „Jetzt gedrosselt“;
throttling or heat only since boot shows in neither (the status page's
note has it).

## Network mode

Hotspot/client switching, the hotspot password and the DNS wildcard belong
to zm/5-service (`zm wlan …`, service menu). The web interface shows the
mode (`GET /api/system`, `wlan`) and joins a new WLAN (E8):

- `GET /api/system/wlan/networks`: NetworkManager's last scan, strongest
  first, each name once (`ssid`, `signal` in percent or `null`,
  `secure`). No new scan: while the hotspot runs the list is often empty
  or old, so the page always lets the name be typed.
- `POST /api/system/wlan/join` with `{"ssid", "password"}`: name 1–32
  bytes without control characters, password empty (open network) or
  8–63 printable ASCII characters; else 422 at the field. 202 once
  `zeitmaschine-wlan-join.service` has taken the request, a few seconds
  before the hotspot goes down; 409 while a join runs; 503 if the unit
  does not take it (the WLAN stays as it is). The password goes to root
  in a mode-600 file of the web service's own runtime folder, never onto
  a command line, into a log or back in an answer.
- `GET /api/system`, `wlan.join`: the last join this boot, or `null`:
  `ssid`, `state` (`joining`, `connected`, `failed`) and for `failed` the
  `reason` (`wrong_password`, `not_found`, `timeout`, `invalid`,
  `failed`). A failed join brings the hotspot back, so a phone that joins
  it again reads why.

## Worktrees

The web session works only in its own worktree on zm/5-web, never in the
zm/5-service checkout. zm/5-service never writes to zm/5-web.
