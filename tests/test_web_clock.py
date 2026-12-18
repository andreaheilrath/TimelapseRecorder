"""The phone sets the Pi's clock (real time, step 3.1): L9, decision 4."""

import contextlib
import errno
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import ANY

import pytest
from web_helpers import web

from zeitmaschine.core.clock import (
    CLOCK_MARKER_FILE,
    ClockMarker,
    clock_confirmed,
    read_marker,
    write_marker,
)
from zeitmaschine.web.clock import UNIX_MS_FLOOR, UNIX_MS_LIMIT
from zeitmaschine.web.system import FakeSystem

PI_S = 1_780_000_000.0
PI_MS = 1_780_000_000_000
EARLIER = datetime(2026, 5, 27, 9, 0, tzinfo=timezone(timedelta(hours=2)))
THIS_BOOT = ClockMarker("b1", "ntp", EARLIER)
LAST_BOOT = ClockMarker("b0", "phone", EARLIER)
# Written when timedatectl confirms the clock, at the time it does.
NTP_MARKER = ClockMarker("b1", "ntp", ANY)
HOUR_MS = 3_600_000


def phone_marker(phone_ms):
    """The marker a phone time of phone_ms writes in boot b1."""
    return ClockMarker(
        "b1", "phone", datetime.fromtimestamp(phone_ms / 1000, UTC)
    )


def clock_web(tmp_path, system):
    """The app over tmp_path with the Pi's clock at PI_S."""
    return web(tmp_path, system=system, clock=lambda: PI_S)


@pytest.mark.parametrize(
    "boot, marker, ntp, phone_ms, error, answer, set_to, marker_after",
    [
        pytest.param(
            None,
            None,
            False,
            PI_MS + HOUR_MS,
            None,
            {"set": False, "reason": "not_supported"},
            [],
            None,
            id="no boot id",
        ),
        pytest.param(
            None,
            None,
            True,
            PI_MS + HOUR_MS,
            None,
            {"set": False, "reason": "not_supported"},
            [],
            None,
            id="no boot id, network time",
        ),
        pytest.param(
            "b1",
            THIS_BOOT,
            False,
            PI_MS + HOUR_MS,
            None,
            {"set": False, "reason": "already_confirmed"},
            [],
            THIS_BOOT,
            id="marker of this boot",
        ),
        pytest.param(
            "b1",
            THIS_BOOT,
            False,
            UNIX_MS_FLOOR - 1,
            None,
            {"set": False, "reason": "already_confirmed"},
            [],
            THIS_BOOT,
            id="marker of this boot, implausible phone",
        ),
        pytest.param(
            "b1",
            None,
            True,
            PI_MS + HOUR_MS,
            None,
            {"set": False, "reason": "already_confirmed"},
            [],
            NTP_MARKER,
            id="network time",
        ),
        pytest.param(
            "b1",
            None,
            True,
            UNIX_MS_FLOOR - 1,
            None,
            {"set": False, "reason": "already_confirmed"},
            [],
            NTP_MARKER,
            id="network time, implausible phone",
        ),
        pytest.param(
            "b1",
            LAST_BOOT,
            False,
            PI_MS + 50 * HOUR_MS,
            None,
            {"set": True, "reason": None},
            [(PI_MS + 50 * HOUR_MS) / 1000],
            phone_marker(PI_MS + 50 * HOUR_MS),
            id="days after a power cut, marker of the last boot",
        ),
        pytest.param(
            "b1",
            None,
            False,
            PI_MS - 5 * HOUR_MS,
            None,
            {"set": True, "reason": None},
            [(PI_MS - 5 * HOUR_MS) / 1000],
            phone_marker(PI_MS - 5 * HOUR_MS),
            id="phone hours behind the Pi",
        ),
        pytest.param(
            "b1",
            None,
            False,
            UNIX_MS_FLOOR,
            None,
            {"set": True, "reason": None},
            [UNIX_MS_FLOOR / 1000],
            phone_marker(UNIX_MS_FLOOR),
            id="phone at 2026-01-01",
        ),
        pytest.param(
            "b1",
            None,
            False,
            UNIX_MS_FLOOR - 1,
            None,
            {"set": False, "reason": "implausible"},
            [],
            None,
            id="phone before 2026",
        ),
        pytest.param(
            "b1",
            None,
            False,
            PI_MS + HOUR_MS,
            OSError(errno.EPERM, "Operation not permitted"),
            {"set": False, "reason": "failed"},
            [(PI_MS + HOUR_MS) / 1000],
            None,
            id="system refuses",
        ),
    ],
)
def test_the_phone_sets_the_clock_only_while_unconfirmed_and_plausible(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    tmp_path, boot, marker, ntp, phone_ms, error, answer, set_to, marker_after
):
    if marker is not None:
        write_marker(tmp_path, marker.boot_id, marker.source, marker.wall)
    system = FakeSystem(boot=boot, ntp_synchronized=ntp, set_clock_error=error)

    with clock_web(tmp_path, system) as client:
        response = client.post("/api/system/clock", json={"unix_ms": phone_ms})

    assert response.status_code == 200
    assert response.json() == answer
    assert system.clock_sets == set_to
    assert read_marker(tmp_path) == marker_after


def test_the_phone_corrects_a_clock_only_the_battery_clock_confirmed(
    tmp_path,
):
    write_marker(tmp_path, "b1", "rtc", EARLIER)
    system = FakeSystem(boot="b1", has_rtc=True)

    with clock_web(tmp_path, system) as client:
        answers = [
            client.post("/api/system/clock", json={"unix_ms": ms}).json()
            for ms in (PI_MS + HOUR_MS, PI_MS)
        ]

    assert answers == [
        {"set": True, "reason": None},
        {"set": False, "reason": "already_confirmed"},
    ]
    assert system.clock_sets == system.rtc_sets == [PI_S + 3600]
    assert read_marker(tmp_path) == phone_marker(PI_MS + HOUR_MS)


def test_a_battery_clock_that_refuses_does_not_stop_the_phone(tmp_path, caplog):
    system = FakeSystem(
        boot="b1",
        has_rtc=True,
        set_rtc_error=OSError(errno.EACCES, "Permission denied"),
    )

    with caplog.at_level(logging.ERROR, logger="zeitmaschine.web.clock"):
        with clock_web(tmp_path, system) as client:
            answer = client.post("/api/system/clock", json={"unix_ms": PI_MS})

    assert answer.json() == {"set": True, "reason": None}
    assert read_marker(tmp_path) == phone_marker(PI_MS)
    [record] = caplog.records
    assert "battery clock" in record.getMessage()


def test_of_two_phones_at_once_only_the_first_sets_the_clock(tmp_path):
    meeting = threading.Barrier(2, timeout=1.0)

    class Meeting(FakeSystem):
        """Both requests meet here unless one waits for the other."""

        def clock_confirmed(self, data_dir, boot):
            # Alone, the barrier breaks after its timeout: go on.
            with contextlib.suppress(threading.BrokenBarrierError):
                meeting.wait()
            return super().clock_confirmed(data_dir, boot)

    system = Meeting(boot="b1")

    def post(phone_ms):
        return client.post(
            "/api/system/clock", json={"unix_ms": phone_ms}
        ).json()

    with clock_web(tmp_path, system) as client, ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(post, [PI_MS + HOUR_MS, PI_MS + 100_000]))

    assert sorted(answers, key=lambda answer: answer["set"]) == [
        {"set": False, "reason": "already_confirmed"},
        {"set": True, "reason": None},
    ]
    assert len(system.clock_sets) == 1


def test_a_clock_set_by_the_phone_is_confirmed_for_the_recorder(tmp_path):
    def no_timedatectl(*_args, **_kwargs):
        pytest.fail("the marker confirms the clock without timedatectl")

    with clock_web(tmp_path, FakeSystem(boot="b1")) as client:
        client.post("/api/system/clock", json={"unix_ms": PI_MS + HOUR_MS})

    assert clock_confirmed(
        tmp_path,
        "b1",
        failed=pytest.fail,
        platform="linux",
        run=no_timedatectl,
    )


def test_a_refused_set_is_logged_with_its_errno(tmp_path, caplog):
    system = FakeSystem(
        boot="b1",
        set_clock_error=OSError(errno.EPERM, "Operation not permitted"),
    )

    with caplog.at_level(logging.ERROR, logger="zeitmaschine.web.clock"):
        with clock_web(tmp_path, system) as client:
            client.post("/api/system/clock", json={"unix_ms": PI_MS})

    [record] = caplog.records
    assert f"errno {errno.EPERM}" in record.getMessage()


def test_a_set_clock_without_its_marker_stays_unconfirmed(tmp_path):
    """The next request sets it again and retries the marker."""
    # A folder in the marker's place: it can neither be written nor read.
    (tmp_path / CLOCK_MARKER_FILE).mkdir()
    system = FakeSystem(boot="b1")

    with clock_web(tmp_path, system) as client:
        answers = [
            client.post("/api/system/clock", json={"unix_ms": PI_MS + i}).json()
            for i in range(2)
        ]

    assert answers == [{"set": True, "reason": "not_confirmed"}] * 2
    assert system.clock_sets == [PI_S, PI_S + 0.001]


@pytest.mark.parametrize(
    "body",
    [
        {"unix_ms": "1780000000000"},
        {"unix_ms": 1780000000000.0},
        {"unix_ms": 1.5},
        {"unix_ms": True},
        {"unix_ms": None},
        {"unix_ms": -1},
        {"unix_ms": UNIX_MS_LIMIT},
        {"unix_ms": 10**30},
        {},
    ],
)
def test_a_phone_time_is_a_non_negative_integer(tmp_path, body):
    system = FakeSystem(boot="b1")

    with clock_web(tmp_path, system) as client:
        response = client.post("/api/system/clock", json=body)

    assert response.status_code == 422
    assert not system.clock_sets
