"""Command line: `python -m zeitmaschine <command>`, see --help."""

import argparse
import contextlib
import logging
import sys
from pathlib import Path

from zeitmaschine.core.config import DEFAULT_DATA_DIR, Config, load_config
from zeitmaschine.core.migrations import MigrationError, migrate
from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.core.scenes.edit import new_scene
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    MAX_INTERVAL_S,
    MIN_INTERVAL_S,
    SCENE_FILE,
    SCENES_DIR,
    SceneError,
)

# Where the old installation kept its projects (import-legacy).
DEFAULT_LEGACY_DIR = Path("~/TimelapseRecorder/projects")
_WEB_SHUTDOWN_S = 3.0
# sysexits' EX_CONFIG. Not argparse's 2, after which systemd gives up on
# the web service: after this one it keeps restarting it, so the web
# interface comes back on its own once config.toml is fixed.
CONFIG_ERROR = 78


# pylint: disable-next=too-many-return-statements
def main(argv: list[str] | None = None) -> int:
    """Run a subcommand; returns the exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        # Only the player reads keys through pygame; checking their names
        # loads it, which every other process need not pay for.
        config = load_config(
            args.data_dir.expanduser(),
            check_keys=args.command in ("play", "bench"),
        )
    except ValueError as error:
        print(f"{parser.prog}: error: {error}", file=sys.stderr)
        return CONFIG_ERROR
    if args.command == "record":
        # Here, not at the top: the recorder loads OpenCV, which the player
        # need not pay for at startup.
        from zeitmaschine.recorder.recorder import (  # pylint: disable=import-outside-toplevel
            record,
        )

        return record(config)
    if args.command == "scene":
        return _scene(args, config.data_dir, parser)
    if args.command == "import-legacy":
        return _import_legacy(args, config.data_dir)
    if args.command == "migrate":
        return _migrate(args, config.data_dir)
    if args.command == "watch-desktop":
        # pylint: disable-next=import-outside-toplevel
        from zeitmaschine.pi import watcher

        return watcher.run(config)
    if args.command == "web":
        return _web(args, config)
    return _play_or_bench(args, config, parser)


# The imports below count as locals.
# pylint: disable-next=too-many-locals
def _play_or_bench(
    args: argparse.Namespace, config: Config, parser: argparse.ArgumentParser
) -> int:
    # Here, not at the top: these load pygame, which the web service and the
    # recorder need not pay for.
    # pylint: disable=import-outside-toplevel
    from zeitmaschine.inputs.keyboard import play_source
    from zeitmaschine.pi.system import linux_actions, log_only_actions
    from zeitmaschine.player.app import (
        Player,
        display_config,
        wait_for_display,
    )
    from zeitmaschine.player.bench import bench

    if args.command == "play" and not args.windowed:
        wait_for_display()
    display = display_config(config.display, args.windowed)
    catalog = Catalog(
        config.data_dir,
        live_frisch_intervalle=config.params.live_frisch_intervalle,
    )
    if args.command == "play":
        try:
            source = play_source(config)
        except ValueError as error:
            parser.error(str(error))
        actions = (
            linux_actions() if sys.platform == "linux" else log_only_actions()
        )
        Player(config, catalog, display, source, actions).run()
        return 0
    try:
        result = bench(
            config,
            catalog,
            display,
            args.p1_seconds,
            args.p2_seconds,
            scene_id=args.scene,
        )
    except ValueError as error:
        parser.error(str(error))
    for line in result.lines:
        print(line)
    return 0 if result.passed else 1


# One local per subcommand's parser.
# pylint: disable-next=too-many-locals
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zeitmaschine")
    commands = parser.add_subparsers(dest="command", required=True)
    play_parser = commands.add_parser("play", help="run the player")
    bench_parser = commands.add_parser(
        "bench", help="measure P1 and P2 on one scene"
    )
    record_parser = commands.add_parser(
        "record", help="capture camera frames into the live scene"
    )
    scene_parser = commands.add_parser("scene", help="create or list scenes")
    web_parser = commands.add_parser(
        "web", help="serve the web interface (status, scenes, camera)"
    )
    web_parser.add_argument(
        "--host", help="address to listen on (default: [web] host, 0.0.0.0)"
    )
    web_parser.add_argument(
        "--port", type=int, help="port to listen on (default: [web] port, 80)"
    )
    scene_commands = scene_parser.add_subparsers(dest="action", required=True)
    new_parser = scene_commands.add_parser(
        "new", help="create a scene and make it the only live one"
    )
    new_parser.add_argument("title", help="shown on the preview card")
    list_parser = scene_commands.add_parser("list", help="list the scenes")
    import_parser = scene_commands.add_parser(
        "import-frames",
        help="import a folder of JPEG stills as a scene that is not live,"
        " or add its new stills to that scene",
    )
    import_parser.add_argument("dir", type=Path, help="folder of the stills")
    import_parser.add_argument(
        "--title", required=True, help="shown on the preview card"
    )
    for sub in (new_parser, import_parser):
        sub.add_argument(
            "--interval",
            type=float,
            metavar="S",
            help="seconds between frames, at least 1 (default 30)",
        )
    legacy_parser = commands.add_parser(
        "import-legacy",
        help="import the old installation's projects as scenes that are not"
        " live, or add their new frames",
    )
    legacy_parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        help=f"the old projects folder (default {DEFAULT_LEGACY_DIR})",
    )
    migrate_parser = commands.add_parser(
        "migrate", help="bring the data folder to the current format"
    )
    for sub in (legacy_parser, migrate_parser):
        sub.add_argument(
            "--dry-run", action="store_true", help="only list what it would do"
        )
    watch_parser = commands.add_parser(
        "watch-desktop",
        help="while the desktop runs, |< and >| held return to the player"
        " (Linux)",
    )
    data_parsers = (
        play_parser,
        bench_parser,
        record_parser,
        web_parser,
        new_parser,
    )
    for sub in (
        *data_parsers,
        watch_parser,
        list_parser,
        import_parser,
        legacy_parser,
        migrate_parser,
    ):
        sub.add_argument(
            "--data-dir", type=Path, default=DEFAULT_DATA_DIR, metavar="D"
        )
    for sub in (play_parser, bench_parser):
        sub.add_argument(
            "--windowed", action="store_true", help="a 540x960 window"
        )
    bench_parser.add_argument(
        "--p1-seconds",
        type=float,
        default=600.0,
        metavar="N",
        help="time played at 1x for P1 (spec: 10 min)",
    )
    bench_parser.add_argument(
        "--p2-seconds",
        type=float,
        default=30.0,
        metavar="N",
        help="time scrubbed at SPUL_MAX for P2",
    )
    bench_parser.add_argument(
        "--scene", metavar="ID", help="scene to play (default: the longest)"
    )
    return parser


def _scene(
    args: argparse.Namespace, data_dir: Path, parser: argparse.ArgumentParser
) -> int:
    if args.action == "new":
        interval = (
            DEFAULT_INTERVAL_S if args.interval is None else args.interval
        )
        _check_interval(interval, parser)
        try:
            scene_id = new_scene(data_dir, args.title, interval)
        except ValueError as error:
            parser.error(str(error))
        print(f"{scene_id} is the live scene")
        return 0
    if args.action == "import-frames":
        if args.interval is not None:
            _check_interval(args.interval, parser)
        return _import_frames(args, data_dir)
    catalog = Catalog(data_dir)
    print("id\ttitle\tlive\tframes\tinterval_s")
    for info in catalog.scenes():
        scene = catalog.scene(info.id)
        interval = scene.meta.interval_s if scene else ""
        live = "live" if info.is_live else "-"
        print(
            f"{info.id}\t{info.title}\t{live}\t{info.frame_count}\t{interval}"
        )
    return 0


def _web(args: argparse.Namespace, config: Config) -> int:
    # Here, not at the top: player and recorder need not load FastAPI.
    # pylint: disable=import-outside-toplevel
    import uvicorn

    from zeitmaschine.web.app import Server, create_app
    from zeitmaschine.web.system import LinuxSystem

    server = Server(
        uvicorn.Config(
            create_app(config, LinuxSystem()),
            host=args.host or config.web.host,
            port=config.web.port if args.port is None else args.port,
            # Keep the logging set up in main() instead of uvicorn's own.
            log_config=None,
            # Server ends the event streams; this is the backstop for a
            # response that still hangs.
            timeout_graceful_shutdown=_WEB_SHUTDOWN_S,
        )
    )
    # As uvicorn.run(): the shutdown on Ctrl-C is already clean, but
    # uvicorn re-raises the captured SIGINT afterwards. A failed start
    # does not return here; uvicorn exits with code 3.
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    return 0


def _check_interval(interval: float, parser: argparse.ArgumentParser) -> None:
    # not >=, so NaN is refused as well.
    if not interval >= MIN_INTERVAL_S:
        parser.error(
            f"--interval {interval:g} is below the minimum of"
            f" {MIN_INTERVAL_S:g} s"
        )
    if interval > MAX_INTERVAL_S:
        parser.error(
            f"--interval {interval:g} is above the maximum of"
            f" {MAX_INTERVAL_S:g} s"
        )


def _import_frames(args: argparse.Namespace, data_dir: Path) -> int:
    # Here, not at the top: simplejpeg loads numpy, which the watcher and
    # the web service need not pay for.
    # pylint: disable-next=import-outside-toplevel
    from zeitmaschine.importers.import_frames import import_frames

    try:
        result = import_frames(data_dir, args.dir, args.title, args.interval)
    except (ValueError, SceneError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if not (result.imported or result.skipped):
        print(f"{result.scene_id}: nothing new to import")
    else:
        print(
            f"{result.scene_id}: {result.imported} frames imported"
            f" ({result.linked} linked, {result.copied} copied),"
            f" {result.skipped} skipped"
        )
    return 0


def _import_legacy(args: argparse.Namespace, data_dir: Path) -> int:
    # Here, not at the top: as in _import_frames.
    # pylint: disable-next=import-outside-toplevel
    from zeitmaschine.importers.import_legacy import import_legacy

    path = (args.path or DEFAULT_LEGACY_DIR).expanduser()
    if not path.is_dir():
        if args.path is None:
            print(
                f"Kein altes Projektverzeichnis unter {path} gefunden. Vom"
                " USB-Stick: zm import-legacy /media/xstage/<STICK>/projects",
                file=sys.stderr,
            )
        else:
            print(f"Verzeichnis {path} nicht gefunden.", file=sys.stderr)
        return 1
    try:
        results = import_legacy(data_dir, path, args.dry_run)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    done = "to import" if args.dry_run else "imported"
    for result in results:
        if result.error is not None:
            print(f"{result.project}: refused: {result.error}")
            continue
        skipped = f"{result.skipped} skipped"
        if result.unstamped:
            skipped += f" ({result.unstamped} without a readable time stamp)"
        scene_file = data_dir / SCENES_DIR / result.scene_id / SCENE_FILE
        if not (result.new_scene or scene_file.exists()):
            print(f"{result.project}: no scene, nothing importable, {skipped}")
            continue
        scene = "new" if result.new_scene else "existing"
        print(
            f"{result.project}: {scene} scene {result.scene_id},"
            f" {result.imported} frames {done} ({result.copied} copied),"
            f" {skipped}"
        )
    return 1 if any(result.error for result in results) else 0


def _migrate(args: argparse.Namespace, data_dir: Path) -> int:
    try:
        lines = migrate(data_dir, args.dry_run)
    except MigrationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if not lines:
        print("data format is current")
    for line in lines:
        print(f"dry run: {line}" if args.dry_run else line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
