"""Data migrations: bring a data folder up to the current format version.

VERSION names the format the data is in. Each migration takes the data
from one version to the next; the runner applies the pending ones in order
and writes VERSION after each, so a failed migration leaves VERSION at the
last one that succeeded and the next run starts there. A migration must be
idempotent, never delete or rewrite image data, and leave the data readable
by the previous version: `zm update` rolls code back, never data
(docs/data-format.md).
"""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from zeitmaschine.core.scenes.format import (
    read_data_version,
    write_data_version,
)

logger = logging.getLogger(__name__)

# The format before any migration; data without VERSION is in it.
FIRST_VERSION = 1

Migration = Callable[[Path], None]
# MIGRATIONS[i] takes the data from FIRST_VERSION + i to the next version.
# Format version 1 is current, so there is none yet.
MIGRATIONS: tuple[Migration, ...] = ()


class MigrationError(Exception):
    """The data folder cannot be migrated by this version."""


def migrate(
    data_dir: Path,
    dry_run: bool = False,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> list[str]:
    """Apply the pending migrations in order; a line for each step.

    With dry_run nothing is written and the lines say what would be done.
    Raises MigrationError if VERSION holds no number or one these
    migrations do not know; a failing migration's error propagates.
    """
    try:
        found = read_data_version(data_dir)
    except ValueError as error:
        raise MigrationError(str(error)) from error
    target = FIRST_VERSION + len(migrations)
    # Below the first, the slice below would pick migrations from the end.
    if found is not None and not FIRST_VERSION <= found <= target:
        raise MigrationError(
            f"data format {found} is unknown to this version, which knows"
            f" {FIRST_VERSION} to {target}; update the code"
        )
    version = FIRST_VERSION if found is None else found
    lines = []
    if found is None:
        lines.append(f"write VERSION {version}")
        if not dry_run:
            data_dir.mkdir(parents=True, exist_ok=True)
            write_data_version(data_dir, version)
    for step in migrations[version - FIRST_VERSION :]:
        lines.append(f"migrate {version} -> {version + 1}: {step.__name__}")
        if not dry_run:
            logger.info("%s: %s", data_dir, lines[-1])
            step(data_dir)
            write_data_version(data_dir, version + 1)
        version += 1
    return lines
