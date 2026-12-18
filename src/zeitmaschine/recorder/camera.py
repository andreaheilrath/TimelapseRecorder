"""The camera behind the recorder: OpenCV on the Pi and the Mac, a fake in
tests.

On the Pi the OV2710 sits on USB 2.0, which carries 1920x1080 only as MJPG,
so V4L2 gets that format forced, as the old code did. On the Mac
AVFoundation picks its own format. Both get the configured resolution
requested; the driver may grant another, so CameraInfo reports the one
read back after opening.
"""

import logging
import math
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from zeitmaschine.core.config import CameraSettings

logger = logging.getLogger(__name__)

_BACKENDS = {"v4l2": cv2.CAP_V4L2, "avfoundation": cv2.CAP_AVFOUNDATION}
_MJPG = cv2.VideoWriter.fourcc(*"MJPG")
# V4L2 queues at most this many buffers (VIDEO_MAX_FRAME).
_MAX_BUFFERS = 32


class CameraError(Exception):
    """The camera did not open or delivered no frame."""


@dataclass(frozen=True)
class CameraInfo:
    """What an opened camera delivers.

    buffers is the number of frames the driver queues.
    """

    backend: str
    width: int
    height: int
    buffers: int = 1


class Camera(Protocol):
    """A source of frames; each method raises CameraError on failure."""

    def open(self) -> CameraInfo:
        """Open the device; returns the backend and resolution it got."""

    def read(self) -> np.ndarray:
        """A current frame as BGR pixels, height x width x 3."""

    def close(self) -> None:
        """Release the device; harmless when it is not open."""


@contextmanager
def _as_camera_error() -> Iterator[None]:
    """OpenCV's backends assert in places; that is a camera failure too."""
    # cv2.error is an Exception; pylint cannot look into the C module.
    # pylint: disable=catching-non-exception,bad-exception-cause
    try:
        yield
    except cv2.error as error:
        raise CameraError(f"OpenCV: {error}") from error


def choose_backend(setting: str, platform: str = sys.platform) -> str:
    """The OpenCV backend for the camera setting "auto" or a fixed name."""
    if setting != "auto":
        return setting
    return "v4l2" if platform.startswith("linux") else "avfoundation"


class OpenCvCamera:
    """A camera through OpenCV's VideoCapture."""

    def __init__(self, settings: CameraSettings) -> None:
        self._settings = settings
        self._backend = choose_backend(settings.backend)
        self._capture: cv2.VideoCapture | None = None
        self._buffers = 1

    def open(self) -> CameraInfo:
        """Open the device with the configured settings."""
        self.close()
        with _as_camera_error():
            return self._open()

    def _open(self) -> CameraInfo:
        settings, backend = self._settings, self._backend
        capture = cv2.VideoCapture(settings.device, _BACKENDS[backend])
        if not capture.isOpened():
            capture.release()
            hint = ""
            if backend == "avfoundation":
                # OpenCV only says "not authorized" on stderr; a denied
                # permission looks like any other failure here.
                hint = (
                    "; if access was denied, allow the terminal app in"
                    " System Settings > Privacy & Security > Camera"
                )
            raise CameraError(
                f"camera {settings.device} did not open ({backend}){hint}"
            )
        if backend == "v4l2":
            # The format first: setting it can reset the resolution.
            capture.set(cv2.CAP_PROP_FOURCC, _MJPG)
            # Frames waiting in the queue would be an interval old.
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, settings.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, settings.height)
        fourcc = int(capture.get(cv2.CAP_PROP_FOURCC)) & 0xFFFFFFFF
        if backend == "v4l2" and fourcc != _MJPG:
            logger.warning(
                "camera format %r, not MJPG: USB 2.0 carries 1920x1080 only"
                " as MJPG",
                fourcc.to_bytes(4, "little").decode("latin-1"),
            )
        # The driver may grant more buffers than asked; read() drops each.
        # A driver's garbage must not mean a million grabs or a crash.
        granted = capture.get(cv2.CAP_PROP_BUFFERSIZE)
        self._buffers = (
            int(min(max(granted, 1), _MAX_BUFFERS))
            if math.isfinite(granted)
            else 1
        )
        self._capture = capture
        return CameraInfo(
            backend,
            int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            self._buffers,
        )

    def read(self) -> np.ndarray:
        """A fresh frame from the open camera."""
        if self._capture is None:
            raise CameraError("camera not open")
        with _as_camera_error():
            # The queued frames were taken right after the last read; drop
            # them so the frame is from now, not from an interval ago. A
            # failed grab ends here, without also waiting for read().
            for _ in range(self._buffers):
                if not self._capture.grab():
                    raise CameraError("camera delivered no frame")
            ok, frame = self._capture.read()
        if not ok or frame is None:
            raise CameraError("camera delivered no frame")
        return frame

    def close(self) -> None:
        """Release the device."""
        if self._capture is not None:
            self._capture.release()
            self._capture = None


class FakeCamera:
    """A camera without hardware for tests: frames get brighter per read.

    Set unplugged to make open and read fail, as a camera pulled out does.
    """

    def __init__(self, width: int = 64, height: int = 48) -> None:
        self.width, self.height = width, height
        self.unplugged = False
        self.is_open = False
        self.opens = 0
        self.reads = 0

    def open(self) -> CameraInfo:
        """Open unless unplugged."""
        self.opens += 1
        if self.unplugged:
            raise CameraError("fake camera unplugged")
        self.is_open = True
        return CameraInfo("fake", self.width, self.height)

    def read(self) -> np.ndarray:
        """A gray frame, one step brighter than the last."""
        if self.unplugged or not self.is_open:
            raise CameraError("fake camera delivered no frame")
        self.reads += 1
        return np.full((self.height, self.width, 3), self.reads % 256, np.uint8)

    def close(self) -> None:
        """Close."""
        self.is_open = False
