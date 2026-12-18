"""The camera (step 3.2); no test opens a real camera."""

import logging

import cv2
import numpy as np
import pytest

from zeitmaschine.core.config import CameraSettings
from zeitmaschine.recorder import camera
from zeitmaschine.recorder.camera import (
    CameraError,
    OpenCvCamera,
    choose_backend,
)

MJPG = cv2.VideoWriter.fourcc(*"MJPG")


@pytest.mark.parametrize(
    ("setting", "platform", "backend"),
    [
        ("auto", "linux", "v4l2"),
        ("auto", "darwin", "avfoundation"),
        ("v4l2", "darwin", "v4l2"),
        ("avfoundation", "linux", "avfoundation"),
    ],
)
def test_backend_follows_the_platform_unless_configured(
    setting, platform, backend
):
    assert choose_backend(setting, platform) == backend


class FakeCapture:
    """cv2.VideoCapture without a device: a queue depth, a format, faults."""

    def __init__(self, buffers=1, fourcc=MJPG, grab_ok=True, raise_in=None):
        self.props = {
            cv2.CAP_PROP_BUFFERSIZE: buffers,
            cv2.CAP_PROP_FOURCC: fourcc,
        }
        self.grab_ok, self.raise_in = grab_ok, raise_in
        self.grabs = 0

    def _maybe_fail(self, method):
        if method == self.raise_in:
            # A real OpenCV assertion (cv2.error), as V4L2 can raise one.
            cv2.imencode(".jpg", np.zeros((0, 0, 3), np.uint8))

    def isOpened(self):  # pylint: disable=invalid-name
        """Always open."""
        return True

    def set(self, _prop, _value):
        """Ignore the request, as a driver may."""
        return True

    def get(self, prop):
        """The value the driver granted."""
        self._maybe_fail("get")
        return float(self.props.get(prop, 0))

    def grab(self):
        """Take a frame from the queue."""
        self._maybe_fail("grab")
        self.grabs += 1
        return self.grab_ok

    def read(self):
        """A black frame."""
        self._maybe_fail("read")
        return True, np.zeros((2, 2, 3), np.uint8)

    def release(self):
        """Nothing to release."""


def opencv_camera(monkeypatch, capture, backend="v4l2"):
    """An OpenCvCamera on a FakeCapture."""
    monkeypatch.setattr(camera.cv2, "VideoCapture", lambda *_: capture)
    return OpenCvCamera(CameraSettings(backend=backend))


@pytest.mark.parametrize(
    ("buffers", "grabs"),
    [
        (0, 1),
        (1, 1),
        (4, 4),
        (32, 32),
        # garbage from the driver: at most V4L2's 32, NaN counts as one
        (1e6, 32),
        (-1, 1),
        (float("nan"), 1),
    ],
)
def test_read_drops_every_frame_the_driver_queued(monkeypatch, buffers, grabs):
    capture = FakeCapture(buffers=buffers)
    cam = opencv_camera(monkeypatch, capture)

    assert cam.open().buffers == grabs
    cam.read()
    assert capture.grabs == grabs


@pytest.mark.parametrize(
    "fault",
    [
        {"grab_ok": False},
        {"raise_in": "get"},
        {"raise_in": "grab"},
        {"raise_in": "read"},
    ],
)
def test_every_camera_failure_is_a_camera_error(monkeypatch, fault):
    cam = opencv_camera(monkeypatch, FakeCapture(**fault))

    with pytest.raises(CameraError):
        cam.open()
        cam.read()


def test_a_v4l2_format_other_than_mjpg_is_logged(monkeypatch, caplog):
    yuyv = cv2.VideoWriter.fourcc(*"YUYV")
    cam = opencv_camera(monkeypatch, FakeCapture(fourcc=yuyv))

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.recorder.camera"
    ):
        cam.open()
    assert "'YUYV', not MJPG" in caplog.text
