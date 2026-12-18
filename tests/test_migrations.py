"""Data migrations (step 4.2): VERSION, order, failure, dry run."""

import pytest

from zeitmaschine.__main__ import main
from zeitmaschine.core.migrations import FIRST_VERSION, MIGRATIONS, migrate
from zeitmaschine.core.scenes.format import FORMAT_VERSION, VERSION_FILE


def version(data_dir):
    """The text of VERSION."""
    return (data_dir / VERSION_FILE).read_text(encoding="utf-8")


def recording(calls, *names):
    """Fake migrations that note their name and the VERSION they found."""

    def make(name):
        def step(data_dir):
            calls.append((name, version(data_dir)))

        step.__name__ = name
        return step

    return [make(name) for name in names]


def test_the_migrations_reach_the_current_format_version():
    assert FIRST_VERSION + len(MIGRATIONS) == FORMAT_VERSION


@pytest.mark.parametrize(
    ("before", "out"),
    [
        (None, "write VERSION 1\n"),
        ("1\n", "data format is current\n"),
    ],
)
def test_migrate_writes_a_missing_version_and_leaves_a_current_one(
    tmp_path, capsys, before, out
):
    data_dir = tmp_path / "data"
    if before is not None:
        data_dir.mkdir()
        (data_dir / VERSION_FILE).write_text(before, encoding="utf-8")

    assert main(["migrate", "--data-dir", str(data_dir)]) == 0

    assert version(data_dir) == "1\n"
    assert capsys.readouterr().out == out


def test_pending_migrations_run_in_order_with_version_written_after_each(
    tmp_path,
):
    (tmp_path / VERSION_FILE).write_text("2\n", encoding="utf-8")
    calls = []

    lines = migrate(tmp_path, migrations=recording(calls, "a", "b", "c"))

    assert calls == [("b", "2\n"), ("c", "3\n")]
    assert lines == ["migrate 2 -> 3: b", "migrate 3 -> 4: c"]
    assert version(tmp_path) == "4\n"


def test_a_failing_migration_leaves_version_at_the_last_success(tmp_path):
    calls = []
    first, last = recording(calls, "first", "last")

    def broken(data_dir):
        raise RuntimeError("broken")

    with pytest.raises(RuntimeError):
        migrate(tmp_path, migrations=[first, broken, last])

    assert calls == [("first", "1\n")]
    assert version(tmp_path) == "2\n"


def test_dry_run_writes_nothing_and_lists_the_steps(tmp_path):
    data_dir = tmp_path / "data"
    calls = []

    lines = migrate(data_dir, True, recording(calls, "a"))

    assert lines == ["write VERSION 1", "migrate 1 -> 2: a"]
    assert not calls
    assert not data_dir.exists()


@pytest.mark.parametrize("found", ["2\n", "0\n", "zwei\n"])
def test_an_unknown_version_is_refused(tmp_path, capsys, found):
    (tmp_path / VERSION_FILE).write_text(found, encoding="utf-8")

    assert main(["migrate", "--data-dir", str(tmp_path)]) == 1

    err = capsys.readouterr().err
    assert err.startswith("error: ") and err.count("\n") == 1
    assert version(tmp_path) == found
