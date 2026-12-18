# Findings: Zeitmaschine rebuild

Phase 1 research and probes, 2026-12-03. Read before `plan.md`.

## What exists

- Old player and recorder in one loop: `timelapse.py`, `modules/*.py`.
  Frames are JPEG sequences `projects/<name>/image_<n>.jpg`, not video files.
  Reverse playback is therefore a matter of reading frames in reverse order;
  there is no codec or keyframe problem to solve.
- Elapsed time since program start is encoded as grey values in a 15 px pixel
  grid in the top-left corner of each frame (`camera_capture.py`). Lossy (JPEG),
  relative only, and limited to about 25 days (days × 10 + 4 ≤ 255).
- Buttons are wired through the `gpio-key` device tree overlay and show up as a
  keyboard (keycodes 30/31/32/17/18 = a/s/d/w/e, plus Esc on GPIO 22 and a
  reboot key on GPIO 10). Kernel debouncing comes for free. The README says
  GPIO 18 for "next project", the overlay line says `gpio=27`; unresolved.
- Display is mounted in portrait (`landscape: false`), the camera too; the old
  UI rotates its overlay bar in software.
- Hardware: Raspberry Pi 4 Model B, OV2710 USB camera (MJPG over USB 2.0,
  must be on a USB 2.0 port), five 44 mm illuminated arcade buttons (12 V LEDs,
  not driven today), wooden case with the subject inside.
- The Pi runs Raspberry Pi OS with a desktop. Fresh installs today are Trixie
  (Debian 13), whose Python is 3.13; the Mac here has Python 3.12.3.

## Why the old player stutters

- `cv2.imread` + `cv2.imshow` + a fixed `cv2.waitKey(33)` per frame, all on one
  thread: decode time adds to the delay, no vsync, no prefetch.
- The camera capture runs in the same loop every 30 s and stalls it.
- `cv2.waitKey` reports presses only, never releases, so hold-to-scrub cannot
  be built on it.

## Measured (probes in the scratchpad)

| Probe | Result |
| --- | --- |
| pygame-ce 2.5.8 manylinux aarch64 wheel (cp313): bundled SDL | SDL 2.32.10 with the `KMSDRM`, `wayland`, `offscreen`, `dummy` video drivers compiled in; loads `libdrm`, `libgbm`, `libEGL`, `libGLESv2` from the system at runtime. Running without a desktop should work with the wheel alone. Not run on a Pi. |
| simplejpeg 1.10.1 aarch64 wheel | Bundles libjpeg-turbo 3.2.1; the extension calls `PyEval_SaveThread`, so decoding releases the GIL. |
| Decode on the Mac (M-series), 1920×1080 q85 | 6 ms single thread; 3 threads ≈ 450 frames/s, about 2.7× one thread, which confirms the GIL is released. |
| pygame-ce `_sdl2.video` Renderer with vsync, streaming texture upload on the Mac | Upload 3 ms; frame interval median 8.3 ms (120 Hz display), p99 11 ms. The API path works, including rotation via `Texture.draw(angle=…)`. |
| `evdev` on PyPI | No wheels, sdist only. On the Pi use the Debian package `python3-evdev`. |

The Mac numbers prove the API path, not the Pi's speed. A Pi 4 core is several
times slower than an M-series core; a rough expectation is 25–50 ms per
1080p decode per core, so 3 decode threads should land around 60–100 frames/s.
This is an estimate and must be measured on the Pi (see "Not checked").

## Decisions taken in phase 1 (and why)

- **Stay with Python.** The expensive work (JPEG decode, texture upload) runs in
  C with the GIL released; Python only schedules about 60 calls per second.
  The pure core (transport, director) has no dependencies and would port to
  another language if the Pi benchmark failed.
- **pygame-ce with the SDL2 GPU renderer (`pygame._sdl2.video`)** instead of
  OpenCV windows: vsync, rotation and alpha blending on the GPU.
  `_sdl2.video` is marked experimental in pygame-ce but has been stable for
  years and is what the probe used.
- **Rotation on the GPU, frames stay as recorded.** The camera and the display
  have the same pixel count, so pre-scaled copies would not save decode time.
  This removes a derived frame cache and its invalidation.
- **The recorder becomes its own systemd service.** A hanging camera can then
  never stall playback (P5). Recorder and player share only the scene folder
  format.
- **No read-only root filesystem.** The overlay file system makes the data
  partition read-only too on recent Pi OS releases (forum report, not
  verified on Trixie), and live recording needs writes. Instead: atomic
  writes with fsync, and a tolerant reader for a truncated last index line.

## Pitfalls

- **No clock without network.** The Pi 4 has no battery-backed RTC and
  `fake-hwclock` restores the last saved time after a power cut, so wall
  time can jump backwards or stand still. Recording time must not depend on
  it (spec L8, L9). The user chose "robust without a clock" over an RTC module.
- **GPIO 2 and 3** are the I²C pins with fixed 1.8 kΩ pull-ups. Fine for
  buttons, but they block any later I²C add-on (such as an RTC) unless two
  buttons move.
- **KMSDRM from a systemd service** needs DRM master: the service user must be
  in the `video` and `render` groups, and nothing else (getty, desktop) may
  hold the display. The festival mode therefore boots to `multi-user.target`.
- **Buttons under a desktop session**: gpio-key events also reach the desktop
  as keystrokes. The player grabs the evdev device exclusively (`grab()`).
- **Judder**: 25 fps content on a 60 Hz display shows an uneven 2-3 cadence;
  the base rate is 30 fps (spec `GRUND_FPS`).
- **Docker daemon is not running** on the Mac and `shellcheck` is not
  installed; both are only needed for the optional deployment checks.

## Not checked

- Anything on the real Pi: decode speed, texture upload speed, KMSDRM start
  from systemd, evdev device names, camera via OpenCV on Trixie, behaviour of
  `timedatectl`'s NTP flag. These become `docs/pi-checklist.md`, which the
  user runs on the Pi, and the `bench` command, which reports P1/P2 directly.
- Display model, resolution and refresh rate. Defaults: 1920×1080 at 60 Hz,
  rotation from config.
- RAM of the Pi and the size of the existing projects (cache size is a
  config value).

## Sources

- pygame-ce wheel contents: inspected locally (`pygame_ce-2.5.8-cp313-…-aarch64.whl`).
- [pygame-ce issue 1597, "Cannot initialize display on Raspberry Pi OS Lite"](https://github.com/pygame-community/pygame-ce/issues/1597)
- [Raspberry Pi forums, "Is it possible to run Pygame without startx?"](https://forums.raspberrypi.com/viewtopic.php?t=352136)
- [Raspberry Pi OS Trixie announcement](https://www.raspberrypi.com/news/trixie-the-new-version-of-raspberry-pi-os/)
- [Debian 13 release notes](https://www.debian.org/releases/trixie/release-notes/whats-new.cs.html)
- [simplejpeg on PyPI](https://pypi.org/project/simplejpeg)
- [JPEG decoder benchmark (arXiv 2501.13131)](https://arxiv.org/abs/2501.13131)
- [python-evdev manual (Debian trixie)](https://dyn.manpages.debian.org/trixie/python-evdev-doc/python-evdev.7)
- [Adafruit, Read-Only Raspberry Pi](https://learn.adafruit.com/read-only-raspberry-pi/overview)
- [Linux gpio-keys binding](https://www.kernel.org/doc/Documentation/devicetree/bindings/input/gpio-keys.yaml)
