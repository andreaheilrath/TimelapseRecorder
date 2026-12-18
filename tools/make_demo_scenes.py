"""Write three generated demo scenes into a data folder.

Usage: poetry run python tools/make_demo_scenes.py <data_dir>

One live scene with confirmed wall times, one long scene with recording
times only (and one gap), one short scene without any time info, so all
three kinds of the overlay's time label (O6) can be seen. Refuses to write
into a scenes folder that already holds anything.
"""

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import simplejpeg

from zeitmaschine.core.scenes.format import (
    SCENES_DIR,
    VERSION_FILE,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    write_data_version,
    write_scene_meta,
)

logger = logging.getLogger(__name__)

WIDTH, HEIGHT = 1920, 1080
QUALITY = 85
BAR_WIDTH = 48
SHAPE_SIZE = 240


@dataclass(frozen=True)
class DemoScene:
    """A demo scene: what to write and which time info its frames get.

    times: "wall" (elapsed and confirmed wall time), "elapsed" (elapsed and
    an unconfirmed wall time) or "none".
    """

    slug: str
    meta: SceneMeta
    frame_count: int
    times: str
    tint: tuple[int, int, int]


def demo_scenes(now: datetime) -> list[DemoScene]:
    """The three scenes, the live one ending just before now."""
    live_frames, live_interval = 360, 10.0
    return [
        DemoScene(
            slug="buehne-live",
            meta=SceneMeta(
                title="Aufbau der Bühne",
                description="Live von der Kamera am Eingang",
                live=True,
                interval_s=live_interval,
                start_wall=now - timedelta(seconds=live_interval * live_frames),
            ),
            frame_count=live_frames,
            times="wall",
            tint=(40, 90, 160),
        ),
        DemoScene(
            slug="sonnenblumen",
            meta=SceneMeta(
                title="Sonnenblumenfeld",
                description="Acht Tage, ein Neustart dazwischen",
                live=False,
                interval_s=300.0,
                order=1,
            ),
            frame_count=2400,
            times="elapsed",
            tint=(170, 140, 30),
        ),
        DemoScene(
            slug="zeltaufbau",
            meta=SceneMeta(title="Zeltaufbau", live=False, interval_s=2.0),
            frame_count=100,
            times="none",
            tint=(60, 140, 70),
        ),
    ]


def background(tint: tuple[int, int, int]) -> np.ndarray:
    """A tinted gradient twice the frame width, so it can scroll."""
    y = np.linspace(0.4, 1.0, HEIGHT, dtype=np.float32)[:, None, None]
    x = np.linspace(0.0, 2 * np.pi, 2 * WIDTH, dtype=np.float32)
    wave = (0.75 + 0.25 * np.sin(x))[None, :, None]
    image = y * wave * np.array(tint, dtype=np.float32)
    return image.astype(np.uint8)


def frame_image(wide: np.ndarray, index: int, count: int) -> np.ndarray:
    """Frame index: scrolled gradient, sweeping bar, moving square."""
    shift = (index * 7) % WIDTH
    image = np.ascontiguousarray(wide[:, shift : shift + WIDTH])
    bar_x = int(index / max(count - 1, 1) * (WIDTH - BAR_WIDTH))
    image[:, bar_x : bar_x + BAR_WIDTH] = (
        255 - image[:, bar_x : bar_x + BAR_WIDTH]
    )
    phase = index * 0.05
    x = int((WIDTH - SHAPE_SIZE) * (0.5 + 0.45 * np.cos(phase)))
    y = int((HEIGHT - SHAPE_SIZE) * (0.5 + 0.45 * np.sin(2 * phase)))
    image[y : y + SHAPE_SIZE, x : x + SHAPE_SIZE] = (250, 250, 240)
    return image


def frame_entry(demo: DemoScene, index: int, now: datetime) -> FrameEntry:
    """The frames.csv line of a frame, with the scene's kind of time info."""
    name = f"{index:06d}.jpg"
    if demo.times == "none":
        return FrameEntry(index, name, None, None, False, False)
    interval = demo.meta.interval_s
    if demo.times == "wall":
        start = demo.meta.start_wall
        assert start is not None
        elapsed = index * interval
        wall = start + timedelta(seconds=elapsed)
        return FrameEntry(index, name, elapsed, wall, True, False)
    # A restart halfway: the recorder counted on and marked the gap (L8).
    gap_at = demo.frame_count // 2
    elapsed = index * interval + (6 * 3600 if index >= gap_at else 0)
    start = now - timedelta(days=30)
    wall = start + timedelta(seconds=elapsed)
    return FrameEntry(index, name, elapsed, wall, False, index == gap_at)


def write_scene(scene_dir: Path, demo: DemoScene, now: datetime) -> None:
    """Create the scene folder and write all its frames."""
    scene_dir.mkdir()
    write_scene_meta(scene_dir, demo.meta)
    create_frames_file(scene_dir)
    wide = background(demo.tint)
    for index in range(demo.frame_count):
        jpeg = simplejpeg.encode_jpeg(
            frame_image(wide, index, demo.frame_count), quality=QUALITY
        )
        entry = frame_entry(demo, index, now)
        # The JPEG first, then its line, as the recorder does.
        (scene_dir / entry.file).write_bytes(jpeg)
        append_frame(scene_dir, entry)
    logger.info("%s: %d frames", demo.slug, demo.frame_count)


def main(argv: list[str] | None = None) -> int:
    """Run the tool; returns the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data_dir", type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    scenes_dir = args.data_dir / SCENES_DIR
    if scenes_dir.exists() and any(scenes_dir.iterdir()):
        logger.error("%s is not empty, nothing written", scenes_dir)
        return 1
    started = time.monotonic()
    scenes_dir.mkdir(parents=True, exist_ok=True)
    if not (args.data_dir / VERSION_FILE).exists():
        write_data_version(args.data_dir)
    now = datetime.now().astimezone().replace(microsecond=0)
    demos = demo_scenes(now)
    for demo in demos:
        write_scene(scenes_dir / demo.slug, demo, now)
    frames = sum(demo.frame_count for demo in demos)
    print(
        f"{len(demos)} scenes, {frames} frames in {scenes_dir} "
        f"({time.monotonic() - started:.1f} s)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
