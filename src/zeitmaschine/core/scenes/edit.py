"""Changes to scenes: new and ending recordings, meta updates, order.

The web interface and the recorder are separate processes that both
rewrite scene.toml. Each update reads it again under the meta lock, so
neither writes back an old copy over the other's change.
"""

import itertools
import logging
import math
import shutil
from collections.abc import Collection, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from zeitmaschine.core.scenes.catalog import order_key, pick_live
from zeitmaschine.core.scenes.clock_file import backfill, read_clock
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    FRAMES_FILE,
    MAX_INTERVAL_S,
    META_LOCK,
    MIN_INTERVAL_S,
    SCENE_FILE,
    SCENES_DIR,
    VERSION_FILE,
    FrameEntry,
    SceneError,
    SceneMeta,
    checked_tempo,
    create_frames_file,
    first_frame,
    lock_file,
    read_scene_meta,
    signature,
    slugify,
    write_data_version,
    write_scene_meta,
)

logger = logging.getLogger(__name__)


class NotRecording(Exception):
    """The scene a stop names is not the one recording now."""


# The keys the web interface may change, with their exact types.
_UPDATABLE = {
    "title": (str,),
    "description": (str, type(None)),
    "order": (int, type(None)),
    "hidden": (bool,),
    "interval_s": (int, float),
    "live": (bool,),
    "tempo": (int, type(None)),
}
# The keys an ending may change on the scene it ends (L11).
_ENDING = ("title", "description", "hidden")


def update_scene_meta(scene_dir: Path, **changes: Any) -> SceneMeta:
    """Change keys of a scene's scene.toml; returns the meta as written.

    live can only be switched off: going live must stop every other scene
    (L1), which only new_scene() does. A plain write of the keys given:
    ending a recording with its pause and place (L10, L11) is end_live()'s.
    Raises ValueError for any other key, a wrong type, an empty title or an
    interval out of bounds.
    """
    changes = _checked_changes(changes, _UPDATABLE)
    # Resolved, as the parent of a relative path like "a" is not the data dir.
    with lock_file(scene_dir.resolve().parent.parent / META_LOCK):
        meta = replace(read_scene_meta(scene_dir / SCENE_FILE), **changes)
        write_scene_meta(scene_dir, meta)
    return meta


def set_scene_order(
    data_dir: Path, ids: Sequence[str], listed: Sequence[str] | None = None
) -> None:
    """Number the scenes 1, 2, … in the order of ids (L1).

    ids must hold each scene the catalog lists, hidden ones included,
    exactly once, else ValueError: a scene left out would keep an old
    number among the new ones. listed: those ids from a catalog the caller
    just refreshed; without it catalog_order() lists them. Listed before
    taking the lock either way, so the recorder never waits on a listing.
    """
    if listed is None:
        listed = catalog_order(data_dir)
    if len(set(ids)) != len(ids) or set(ids) != set(listed):
        raise ValueError(
            f"order must name each scene once: {sorted(listed)},"
            f" got {list(ids)}"
        )
    with lock_file(data_dir / META_LOCK):
        number_scenes(data_dir, ids)


def stop_live(
    data_dir: Path,
    listed: Sequence[str] | None = None,
    *,
    scene: str | None = None,
    **changes: Any,
) -> str | None:
    """End the recording; the id that was recording, if any.

    As end_live() does it, with changes (title, description, hidden)
    checked as update_scene_meta() checks them, else ValueError before any
    write. scene: the id the caller means to end; if another scene is
    recording, NotRecording is raised under the lock and nothing written,
    so the fields meant for one scene never land on another. listed: as
    for end_live(); without it catalog_order() lists them, before the lock
    is taken.
    """
    changes = _checked_changes(changes, _ENDING)
    if listed is None:
        listed = catalog_order(data_dir)
    with lock_file(data_dir / META_LOCK):
        if scene is not None:
            recording = _recording(_flagged_live(data_dir))
            if recording is not None and recording != scene:
                raise NotRecording(f"{scene} is not recording, {recording} is")
        return end_live(data_dir, listed, **changes)


def end_live(
    data_dir: Path, listed: Sequence[str], **changes: Any
) -> str | None:
    """Switch off live and paused on every live scene; hold the meta lock.

    How a recording ends (L11), for stop_live() and new_scene()
    alike. The scene that was recording, which pick_live() chooses as
    recorder and catalog do (L1), also takes the checked changes and
    becomes the first scene that is not live: order 1, the others 2, 3, …
    as _place_others() numbers them. listed: the ids in the catalog's
    display order, hidden ones included, as catalog_order() gives them.
    Returns the id that was recording, None if none was.

    Written so a crash at any point leaves at most one scene live: first
    the other live ones are switched off, then the others numbered, the
    recording one last. Until that last write it is still live, so a
    new_scene() cut short leaves it recording. Only these live writes
    raise; numbering the others is best effort.
    """
    live = _flagged_live(data_dir)
    scene_id = _recording(live)
    for name, (scene_dir, meta, _) in live.items():
        if name != scene_id:
            write_scene_meta(scene_dir, replace(meta, live=False, paused=False))
            logger.info("scene %s is no longer live", name)
    if scene_id is None:
        return None
    _place_others(data_dir, scene_id, listed)
    scene_dir, meta, _ = live[scene_id]
    write_scene_meta(
        scene_dir,
        replace(meta, live=False, paused=False, order=1, **changes),
    )
    logger.info("scene %s is no longer live", scene_id)
    return scene_id


def _place_others(data_dir: Path, ended: str, listed: Sequence[str]) -> None:
    """Number the scenes but ended 2, 3, …; hold the meta lock (L11).

    In the order of their order as read now, so a reorder made after the
    listing is kept; ties and scenes without one stay in listed order.
    A scene with frames made after the listing comes after them. First
    the scenes whose number falls (none counts as falling) are written,
    from the first to the last, then those whose number grows, from the
    last to the first: as the sort leaves the old orders of the listed
    ones rising, a crash midway keeps them in order. Best effort: a
    scene that cannot be read or written keeps its order, with a warning,
    and the ending goes on (P7).
    """
    scenes_dir = data_dir / SCENES_DIR
    metas: dict[str, SceneMeta] = {}
    for slug in listed:
        if slug == ended:
            continue
        try:
            metas[slug] = read_scene_meta(scenes_dir / slug / SCENE_FILE)
        except SceneError as error:
            logger.warning("scene %s not placed: %s", slug, error)
    ids = sorted(
        metas, key=lambda s: (metas[s].order is None, metas[s].order or 0)
    )
    ids += _unlisted(data_dir, {*listed, ended}, metas)
    numbered = list(enumerate(ids, start=2))
    falling = [
        (number, slug)
        for number, slug in numbered
        if metas[slug].order is None or metas[slug].order > number
    ]
    growing = [
        (number, slug)
        for number, slug in numbered
        if metas[slug].order is not None and metas[slug].order < number
    ]
    for number, slug in falling + growing[::-1]:
        try:
            write_scene_meta(
                scenes_dir / slug, replace(metas[slug], order=number)
            )
        except OSError as error:
            logger.warning("scene %s not placed: %s", slug, error)


def _unlisted(
    data_dir: Path, listed: Collection[str], metas: dict[str, SceneMeta]
) -> list[str]:
    """Scenes with frames that listed lacks, in catalog order; their metas.

    A frameless one, like the scene new_scene() is making, is not shown,
    so it needs no number.
    """
    keys = {}
    try:
        folders = sorted((data_dir / SCENES_DIR).iterdir())
    except OSError:
        return []
    for folder in folders:
        if folder.name in listed or folder.name.startswith("."):
            continue
        try:
            meta = read_scene_meta(folder / SCENE_FILE)
            first = _first_shown(folder)
        except (SceneError, OSError):
            continue
        if first is not None:
            metas[folder.name] = meta
            keys[folder.name] = order_key(folder.name, meta, first, False)
    return sorted(keys, key=keys.__getitem__)


def _first_shown(folder: Path) -> FrameEntry | None:
    """The first frame as the catalog shows it, back-filled (L9).

    Its wall can place the scene (L1), so an order from the raw line
    would differ from the one shown. An unreadable clock.csv leaves it
    raw, as the catalog does (S10).
    """
    first = first_frame(folder)
    if first is None:
        return None
    try:
        lines = read_clock(folder)
    except OSError:
        return first
    return backfill([first], lines)[0]


def catalog_order(data_dir: Path) -> list[str]:
    """The ids a new catalog lists, hidden ones included, in its order.

    Without building one: the order needs only each scene.toml and the
    first frame (L1: a scene without start_wall starts at it, one without
    frames is not listed unless live), so frames.csv is read up to that,
    and clock.csv to back-fill it.
    Call it before taking the meta lock all the same, unless a stale
    list would do harm and the caller is rare, as trash.py's moves are.
    """
    try:
        folders = sorted(
            path
            for path in (data_dir / SCENES_DIR).iterdir()
            if path.is_dir() and not path.name.startswith(".")
        )
    except OSError:
        return []
    loaded = {}
    for folder in folders:
        try:  # what the catalog skips (S10)
            meta = read_scene_meta(folder / SCENE_FILE)
            sig = signature(folder / FRAMES_FILE)
            first = None if sig is None else _first_shown(folder)
        except (SceneError, OSError):
            continue
        mtime = 0.0 if sig is None else sig.mtime_ns / 1e9
        loaded[folder.name] = (meta, first, mtime)
    live = pick_live(
        {slug: mtime for slug, (meta, _, mtime) in loaded.items() if meta.live}
    )
    keys = {
        slug: order_key(slug, meta, first, slug == live)
        for slug, (meta, first, _) in loaded.items()
        if first is not None or slug == live
    }
    return sorted(keys, key=keys.__getitem__)


def pause_live(data_dir: Path, paused: bool) -> str | None:
    """Pause or resume the recording scene (L10); its id, None if none.

    Picked and written under one lock, as retime_live() does. A scene
    that already is as asked is not written again.
    """
    with lock_file(data_dir / META_LOCK):
        live = _flagged_live(data_dir)
        scene_id = _recording(live)
        if scene_id is None:
            return None
        scene_dir, meta, _ = live[scene_id]
        if meta.paused != paused:
            write_scene_meta(scene_dir, replace(meta, paused=paused))
            logger.info(
                "scene %s %s", scene_id, "paused" if paused else "resumed"
            )
    return scene_id


def live_scenes(data_dir: Path) -> list[tuple[Path, SceneMeta]]:
    """The scenes flagged live, read from their scene.toml files alone.

    Not the catalog: it reads every frame of every scene, which would cost
    the player (P5). The one pick_live() chooses comes first.
    """
    live, mtimes = {}, {}
    try:
        folders = list((data_dir / SCENES_DIR).iterdir())
    except FileNotFoundError:
        return []
    for folder in folders:
        if folder.name.startswith("."):
            continue
        try:
            meta = read_scene_meta(folder / SCENE_FILE)
        except SceneError:
            continue  # not a scene the catalog loads, so not live either
        if not meta.live:
            continue
        try:
            # As the catalog computes it, so both choose alike.
            mtime = (folder / FRAMES_FILE).stat().st_mtime_ns / 1e9
        except FileNotFoundError:
            mtime = 0.0
        except OSError:
            continue
        live[folder.name], mtimes[folder.name] = (folder, meta), mtime
    first = pick_live(mtimes)
    return sorted(live.values(), key=lambda scene: scene[0].name != first)


def new_scene(
    data_dir: Path,
    title: str,
    interval_s: float = DEFAULT_INTERVAL_S,
    *,
    description: str | None = None,
    listed: Sequence[str] | None = None,
) -> str:
    """Create a scene and make it the only live one (L1); returns its id.

    The new scene goes live only after all others stopped being live, so a
    crash in between leaves no live scene, never two. The recording ends
    as end_live() ends it: no longer paused (L10) and placed first after
    the new one (L11). listed: the scenes in the catalog's order, as for
    end_live(); without it catalog_order() lists them, before the lock is
    taken. The new scene starts unpaused. If the ending fails, the new
    folder is removed again and the error raised on.
    """
    if not (math.isfinite(interval_s) and interval_s > 0):
        raise ValueError(f"interval must be positive: {interval_s}")
    scenes_dir = data_dir / SCENES_DIR
    if listed is None:
        # Without a scenes folder there is nothing to list or warn about.
        listed = catalog_order(data_dir) if scenes_dir.exists() else []
    scenes_dir.mkdir(parents=True, exist_ok=True)
    # Under the lock, so the recorder cannot write an old scene.toml back
    # in between and leave two scenes live (L1).
    with lock_file(data_dir / META_LOCK):
        if not (data_dir / VERSION_FILE).exists():
            write_data_version(data_dir)
        slug = slugify(title)
        for number in itertools.count(1):
            scene_dir = scenes_dir / (
                slug if number == 1 else f"{slug}-{number}"
            )
            try:
                scene_dir.mkdir()
                break
            except FileExistsError:
                continue
        meta = SceneMeta(
            title, live=False, interval_s=interval_s, description=description
        )
        write_scene_meta(scene_dir, meta)
        create_frames_file(scene_dir)
        # Not live yet, so the recording that ends is never this one.
        try:
            end_live(data_dir, listed)
        except Exception:
            # Neither live nor with frames: gone, a retry leaves no
            # neu-2, neu-3 behind. Still under the lock, then raised on.
            shutil.rmtree(scene_dir, ignore_errors=True)
            raise
        write_scene_meta(scene_dir, replace(meta, live=True))
        return scene_dir.name


def retime_live(data_dir: Path, interval_s: float) -> str | None:
    """Set the recording scene's capture interval; its id, None if none.

    Picked and written under one lock: a scene that stops being live
    meanwhile (L1) never gets the interval meant for the recording one.
    """
    interval_s = _checked_interval(interval_s)
    with lock_file(data_dir / META_LOCK):
        live = _flagged_live(data_dir)
        scene_id = _recording(live)
        if scene_id is None:
            return None
        scene_dir, meta, _ = live[scene_id]
        write_scene_meta(scene_dir, replace(meta, interval_s=interval_s))
    return scene_id


def _checked_changes(
    changes: dict[str, Any], allowed: Collection[str]
) -> dict[str, Any]:
    """changes as they may be written, else ValueError.

    Only keys in allowed, each with a type of _UPDATABLE; live only to
    false, a title not empty, an interval within bounds. Text that cannot
    be stored as UTF-8 is refused here, before anything is written.
    """
    for key, value in changes.items():
        if key not in allowed:
            raise ValueError(f"{key} cannot be changed")
        if type(value) not in _UPDATABLE[key]:
            raise ValueError(f"{key}: unexpected value {value!r}")
    if changes.get("live"):
        raise ValueError("live can only be switched off")
    for key in ("title", "description"):
        if isinstance(changes.get(key), str):
            changes[key].encode("utf-8")  # UnicodeEncodeError: a ValueError
    if "title" in changes and not changes["title"].strip():
        raise ValueError("title is empty")
    if changes.get("tempo") is not None:
        checked_tempo(changes["tempo"])
    if "interval_s" in changes:
        changes = changes | {
            "interval_s": _checked_interval(changes["interval_s"])
        }
    return changes


def number_scenes(data_dir: Path, ids: Sequence[str]) -> None:
    """Write order 1, 2, … in the order of ids; hold the meta lock.

    A scene that already has its number is not written again. Raises
    SceneError or OSError for a scene that cannot be read or written; the
    ones before it are numbered by then.
    """
    for number, scene_id in enumerate(ids, start=1):
        scene_dir = data_dir / SCENES_DIR / scene_id
        meta = read_scene_meta(scene_dir / SCENE_FILE)
        if meta.order != number:
            write_scene_meta(scene_dir, replace(meta, order=number))


def _recording(live: dict[str, tuple[Path, SceneMeta, float]]) -> str | None:
    """Of the scenes _flagged_live() found, the one recording (L1)."""
    return pick_live({name: mtime for name, (_, _, mtime) in live.items()})


def _flagged_live(data_dir: Path) -> dict[str, tuple[Path, SceneMeta, float]]:
    """Each scene flagged live: folder, meta and frames.csv mtime.

    Call it holding the meta lock, so what it read is still true.
    """
    live = {}
    try:
        folders = sorted((data_dir / SCENES_DIR).iterdir())
    except FileNotFoundError:
        folders = []  # no scene was ever made
    for scene_dir in folders:
        if scene_dir.name.startswith("."):
            continue
        try:
            meta = read_scene_meta(scene_dir / SCENE_FILE)
        except SceneError:
            continue  # not a scene the catalog loads, so not live either
        if meta.live:
            sig = signature(scene_dir / FRAMES_FILE)
            mtime = 0.0 if sig is None else sig.mtime_ns / 1e9
            live[scene_dir.name] = (scene_dir, meta, mtime)
    return live


def _checked_interval(interval_s: float) -> float:
    """interval_s as a float within bounds, else ValueError."""
    try:
        interval_s = float(interval_s)
    except OverflowError:  # a JSON int too large for a float
        raise ValueError("interval_s is too large") from None
    if not MIN_INTERVAL_S <= interval_s <= MAX_INTERVAL_S:
        raise ValueError(
            f"interval_s must be {MIN_INTERVAL_S} to {MAX_INTERVAL_S} s:"
            f" {interval_s}"
        )
    return interval_s
