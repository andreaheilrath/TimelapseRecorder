"""Thumbnails of frames, scaled down while decoding and kept in memory;
camera pictures turned upright.

libjpeg decodes at 1/8 … 1/1 of the size for a fraction of the work of a
full decode, so a thumbnail costs a few milliseconds per frame. Nothing is
written to disk, so the data dir stays the recorder's.
"""

import asyncio
from collections import OrderedDict
from enum import IntEnum
from pathlib import Path

import numpy as np
import simplejpeg

# Well under the 32 MB the web process may spend on thumbnails.
CACHE_BYTES = 24 * 1024 * 1024
QUALITY = 80


class Turn(IntEnum):
    """Clockwise degrees to turn a camera picture by: the player's
    frame_rotation, so the phone shows it as the player does."""

    NONE = 0
    RIGHT = 90
    UPSIDE_DOWN = 180
    LEFT = 270


def make_thumb(jpeg: bytes, width: int, turn: int = 0) -> bytes:
    """The JPEG decoded at the smallest scale at least width wide once
    turned, then turned."""
    if turn % 180:
        image = simplejpeg.decode_jpeg(jpeg, min_width=0, min_height=width)
    else:
        image = simplejpeg.decode_jpeg(jpeg, min_width=width, min_height=0)
    return simplejpeg.encode_jpeg(_turned(image, turn), quality=QUALITY)


def turn_jpeg(jpeg: bytes, turn: int) -> bytes:
    """The JPEG turned clockwise by turn degrees; as it is for 0."""
    if not turn % 360:
        return jpeg
    image = simplejpeg.decode_jpeg(jpeg)
    return simplejpeg.encode_jpeg(_turned(image, turn), quality=QUALITY)


def _turned(image: np.ndarray, turn: int) -> np.ndarray:
    # rot90 turns counter-clockwise; the encoder wants rows in one piece.
    return np.ascontiguousarray(np.rot90(image, k=-(turn // 90)))


class Thumbs:  # pylint: disable=too-few-public-methods
    """The latest thumbnails, the least recently used dropped first.

    Used on the event loop only; decoding runs in a thread, one at a time,
    so a page full of thumbnails takes one core, not all of the player's.
    """

    def __init__(self, max_bytes: int = CACHE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.cached_bytes = 0
        self._cache: OrderedDict[tuple[Path, int, int, int, int], bytes] = (
            OrderedDict()
        )
        self._decoding = asyncio.Semaphore(1)

    async def get(self, path: Path, width: int, turn: int = 0) -> bytes | None:
        """The frame's thumbnail, turned clockwise by turn degrees; None if
        the file is missing or broken."""
        # A frame never changes once written (decision 14), but a scene
        # deleted by hand may come back under its slug with new frames at
        # the same paths; the file's identity tells them apart.
        try:
            stat = await asyncio.to_thread(path.stat)
        except OSError:
            return None
        key = (path, width, turn, stat.st_ino, stat.st_mtime_ns)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        try:
            async with self._decoding:
                thumb = await asyncio.to_thread(
                    _thumb_of_file, path, width, turn
                )
        except (OSError, ValueError):
            return None
        # Another request may have made it meanwhile; counted once.
        if key not in self._cache:
            self._cache[key] = thumb
            self.cached_bytes += len(thumb)
        while self.cached_bytes > self.max_bytes:
            _, dropped = self._cache.popitem(last=False)
            self.cached_bytes -= len(dropped)
        return thumb


def _thumb_of_file(path: Path, width: int, turn: int) -> bytes:
    return make_thumb(path.read_bytes(), width, turn)
