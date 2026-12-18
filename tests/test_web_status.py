"""The web service's skeleton and status contract (step 5.3)."""

import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
import web_helpers
from web_helpers import EVENT_WAIT_S, read_events

from zeitmaschine.core.scenes.format import (
    HEARTBEAT_FILE,
    SCENES_DIR,
    STATUS_FILE,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    write_scene_meta,
)
from zeitmaschine.web.status import forecast_days
from zeitmaschine.web.system import FakeSystem

NOW = datetime(2026, 7, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
MB = 1024 * 1024
POLL_S = 0.02


def web(data_dir, *, system=None, static_dir=None):
    """A running app over data_dir, its clock fixed at NOW."""
    return web_helpers.web(
        data_dir,
        system=system,
        static_dir=static_dir,
        status_period_s=POLL_S,
        clock=NOW.timestamp,
    )


def write_file(path, text, age_s):
    """Write text, its mtime age_s before NOW."""
    path.write_text(text, encoding="utf-8")
    then = NOW.timestamp() - age_s
    os.utime(path, (then, then))


def write_status(data_dir, age_s=10.0, **values):
    """recorder-status.json with these values, age_s old."""
    write_file(data_dir / STATUS_FILE, json.dumps(values), age_s)


def make_scene(data_dir, slug, *, live, interval_s=30.0, frame_sizes=()):
    """A scene whose frames are files of the given byte sizes."""
    scene_dir = data_dir / SCENES_DIR / slug
    scene_dir.mkdir(parents=True)
    write_scene_meta(scene_dir, SceneMeta(slug.title(), live, interval_s))
    create_frames_file(scene_dir)
    for index, size in enumerate(frame_sizes):
        name = f"{index:06d}.jpg"
        (scene_dir / name).write_bytes(b"\xff" * size)
        entry = FrameEntry(index, name, index * interval_s, None, False, False)
        append_frame(scene_dir, entry)


# --- Status ------------------------------------------------------------------


def test_status_reports_recorder_disk_system_and_player(tmp_path):
    make_scene(tmp_path, "garten", live=True, interval_s=10.0, frame_sizes=[1])
    write_status(
        tmp_path,
        state="recording",
        live_scene="garten",
        last_capture_wall=(NOW - timedelta(seconds=12)).isoformat(),
        last_error="camera: camera 0 did not open (v4l2)",
        last_error_wall="2026-07-01T11:58:02+02:00",
        camera_width=1920,
        camera_height=1080,
    )
    write_file(tmp_path / HEARTBEAT_FILE, '{"pid": 1}', age_s=3.0)
    # Under-voltage now; throttled since boot.
    system = FakeSystem(temperature_c=61.2, throttled_bits=0x40001)

    with web(tmp_path, system=system) as client:
        status = client.get("/api/status").json()

    assert status["recorder"] == {
        "state": "recording",
        "reporting": True,
        "live_scene_id": "garten",
        "live_scene_title": "Garten",
        "paused": False,
        "interval_s": 10.0,
        "last_capture_age_s": 12.0,
        "last_error": "camera: camera 0 did not open (v4l2)",
        "last_error_at": "2026-07-01T11:58:02+02:00",
        "camera_width": 1920,
        "camera_height": 1080,
    }
    assert status["disk"]["min_free_mb"] == 500
    assert isinstance(status["disk"]["free_mb"], int)
    system_status = status["system"]
    assert system_status["cpu_temperature_c"] == 61.2
    assert system_status["uptime_s"] == 3600.0
    assert system_status["version"] == "0.1.0 (abc1234)"
    flags = system_status["throttled"]
    assert {name for name, on in flags.items() if on} == {
        "under_voltage",
        "throttled_occurred",
    }
    assert status["player"] == {"heartbeat_age_s": 3.0}


@pytest.mark.parametrize(
    ("age_s", "reporting"), [(10.0, True), (180.0, True), (181.0, False)]
)
def test_status_file_older_than_three_rewrites_is_not_reporting(
    tmp_path, age_s, reporting
):
    write_status(tmp_path, age_s=age_s, state="recording")

    with web(tmp_path) as client:
        recorder = client.get("/api/status").json()["recorder"]

    assert recorder["reporting"] is reporting


BROKEN = [None, "", "{", "[1, 2]"]


@pytest.mark.parametrize(
    "text",
    [
        *BROKEN,
        '{"state": 5, "last_capture_wall": "gestern", "camera_width": true,'
        ' "last_error_wall": "2026-07-01T11:58:02"}',
    ],
)
def test_broken_status_file_gives_nulls_not_500(tmp_path, text):
    if text is not None:
        write_file(tmp_path / STATUS_FILE, text, age_s=1.0)

    with web(tmp_path) as client:
        response = client.get("/api/status")

    assert response.status_code == 200
    recorder = response.json()["recorder"]
    fields = ("state", "last_capture_age_s", "last_error_at", "camera_width")
    assert {key: recorder[key] for key in fields} == dict.fromkeys(fields)


@pytest.mark.parametrize("text", BROKEN)
def test_broken_heartbeat_gives_null_not_500(tmp_path, text):
    if text is not None:
        write_file(tmp_path / HEARTBEAT_FILE, text, age_s=1.0)

    with web(tmp_path) as client:
        response = client.get("/api/status")

    assert response.status_code == 200
    assert response.json()["player"] == {"heartbeat_age_s": None}


def test_failed_system_probes_give_nulls(tmp_path):
    system = FakeSystem(temperature_c=None, throttled_bits=None, uptime=None)

    with web(tmp_path, system=system) as client:
        status = client.get("/api/status").json()

    assert status["system"] == {
        "cpu_temperature_c": None,
        "throttled": None,
        "uptime_s": None,
        "version": "0.1.0 (abc1234)",
    }


def test_a_failing_first_read_starts_the_service_with_503_until_a_good_one(
    tmp_path,
):
    # SystemStatus refuses a version of None, so every read fails.
    system = FakeSystem(version_text=None)

    with web(tmp_path, system=system) as client:
        failing = client.get("/api/status")
        system.version_text = "0.1.0 (abc1234)"
        deadline = time.monotonic() + EVENT_WAIT_S
        while (
            client.get("/api/status").status_code == 503
            and time.monotonic() < deadline
        ):
            time.sleep(POLL_S)
        recovered = client.get("/api/status")

    assert failing.status_code == 503
    assert failing.json() == {"detail": "Der Status ist noch nicht gelesen."}
    assert recovered.status_code == 200


@pytest.mark.parametrize(
    "live, paused, status_file, expected",
    [
        (True, True, {"state": "paused"}, True),
        (True, True, None, True),  # the recorder does not run
        (True, True, {"state": "stopped"}, True),
        (True, False, {"state": "recording"}, False),
        (True, False, None, False),
        # Only the live scene's pause counts.
        (False, True, {"state": "no_live_scene"}, False),
    ],
)
def test_l10_paused_comes_from_the_live_scene_not_the_recorder(
    tmp_path, live, paused, status_file, expected
):
    make_scene(tmp_path, "garten", live=live, frame_sizes=[1])
    write_scene_meta(
        tmp_path / SCENES_DIR / "garten",
        SceneMeta("Garten", live, 30.0, paused=paused),
    )
    if status_file is not None:
        write_status(tmp_path, **status_file)

    with web(tmp_path) as client:
        recorder = client.get("/api/status").json()["recorder"]

    assert recorder["paused"] is expected
    assert recorder["state"] == (status_file or {}).get("state")


# --- Forecast ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("free_mb", "frame_sizes", "interval_s", "days"),
    [
        # 1 MiB a frame, 1000 frames a day: 10000 MiB above the minimum.
        (10_500, [MB, MB], 86.4, 10.0),
        # The average of the frames counts, not the last one.
        (10_500, [MB // 2, MB, 3 * MB // 2], 86.4, 10.0),
        # Twice the interval, half the rate.
        (10_500, [MB, MB], 172.8, 20.0),
        # Already below the minimum: nothing left.
        (400, [MB, MB], 86.4, 0.0),
        # One frame says too little about the size of a frame.
        (10_500, [MB], 86.4, None),
        (10_500, [], 86.4, None),
        # Free space unreadable.
        (None, [MB, MB], 86.4, None),
        # Empty frames use no space: no rate to forecast from.
        (10_500, [0, 0], 86.4, None),
    ],
)
def test_forecast_is_days_until_free_space_reaches_min_free(
    free_mb, frame_sizes, interval_s, days
):
    forecast = forecast_days(free_mb, 500, frame_sizes, interval_s)

    assert forecast == (None if days is None else pytest.approx(days))


def test_forecast_is_null_without_a_live_scene(tmp_path):
    make_scene(tmp_path, "archiv", live=False, frame_sizes=[MB, MB, MB])

    with web(tmp_path) as client:
        disk = client.get("/api/status").json()["disk"]

    assert disk["forecast_days"] is None


def test_forecast_uses_the_live_scenes_last_20_frames(tmp_path):
    # 20 frames of 1000 bytes after 10 larger ones, which do not count;
    # 1000 frames a day.
    sizes = [5000] * 10 + [1000] * 20
    make_scene(
        tmp_path, "garten", live=True, interval_s=86.4, frame_sizes=sizes
    )

    with web(tmp_path) as client:
        disk = client.get("/api/status").json()["disk"]

    mb_per_day = 1000 * 1000 / MB
    assert disk["forecast_days"] == pytest.approx(
        (disk["free_mb"] - disk["min_free_mb"]) / mb_per_day
    )


# --- Events ------------------------------------------------------------------


def test_events_start_with_a_snapshot_of_every_event_type(tmp_path):
    write_status(tmp_path, state="recording")

    with web(tmp_path) as client, client.stream("GET", "/api/events") as stream:
        events = read_events(stream)
        snapshot = dict([next(events), next(events)])

    assert snapshot["status"]["recorder"]["state"] == "recording"
    assert snapshot["scenes"] == []


def test_events_push_a_status_change_after_a_file_update(tmp_path):
    write_status(tmp_path, state="recording")

    with web(tmp_path) as client, client.stream("GET", "/api/events") as stream:
        events = read_events(stream)
        for _ in range(2):  # the snapshot
            next(events)
        write_status(tmp_path, state="camera_error")
        states = (
            data["recorder"]["state"]
            for name, data in events
            if name == "status"
        )
        assert "camera_error" in states


def test_a_client_that_disconnects_is_removed(tmp_path):
    with web(tmp_path) as client:
        hub = client.app.state.hub
        with client.stream("GET", "/api/events") as first:
            with client.stream("GET", "/api/events") as second:
                # Kept: dropping a reader would close its stream.
                readers = [read_events(first), read_events(second)]
                for reader in readers:
                    next(reader)
                assert len(hub.clients) == 2
            # Closing the stream does not wait for the app to notice.
            deadline = time.monotonic() + EVENT_WAIT_S
            while len(hub.clients) > 1 and time.monotonic() < deadline:
                time.sleep(POLL_S)
            assert len(hub.clients) == 1


def test_closing_the_hub_ends_every_event_stream(tmp_path):
    with web(tmp_path) as client, client.stream("GET", "/api/events") as stream:
        events = read_events(stream)
        next(events)
        client.portal.call(client.app.state.hub.close)

        # Ends instead of waiting for the deadline.
        list(events)


# --- Frontend and routing -----------------------------------------------------


def test_health_answers_ok(tmp_path):
    with web(tmp_path) as client:
        assert client.get("/api/health").json() == {"ok": True}


def test_missing_frontend_answers_a_german_placeholder(tmp_path):
    with web(tmp_path) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "Die Weboberfläche ist noch nicht gebaut." in response.text


@pytest.mark.parametrize("path", ["/", "/szenen", "/szenen/garten"])
def test_frontend_paths_answer_index_html_for_client_routing(tmp_path, path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<p>App</p>", encoding="utf-8")

    with web(tmp_path, static_dir=static) as client:
        response = client.get(path)

    assert response.status_code == 200
    assert response.text == "<p>App</p>"


def test_frontend_files_are_served_as_they_are(tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<p>App</p>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("run()", encoding="utf-8")

    with web(tmp_path, static_dir=static) as client:
        assert client.get("/assets/app.js").text == "run()"


@pytest.mark.parametrize("built", [True, False])
def test_unknown_api_path_is_a_json_404(tmp_path, built):
    static = tmp_path / "static"
    if built:
        static.mkdir()
        (static / "index.html").write_text("<p>App</p>", encoding="utf-8")

    with web(tmp_path, static_dir=static) as client:
        response = client.get("/api/nichts")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_no_docs_page_loads_from_another_host(tmp_path):
    with web(tmp_path) as client:
        for path in ("/docs", "/redoc"):
            assert "https://" not in client.get(path).text
