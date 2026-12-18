#!/usr/bin/env bash
# Developer commands for the Zeitmaschine project. Usage: ./tool.sh <command>
set -euo pipefail
cd "$(dirname "$0")"

PY_PATHS=(src tests tools)
STATIC_DIR=src/zeitmaschine/web/static
GENERATED_API=src/shared/api/generated.ts

usage() {
    echo "usage: $0 {init|run|test|test-slow|lint|fmt|lock|test-install" \
        "|openapi|web-init|web-dev|web-build} [args...]" >&2
    exit 2
}

require_web_modules() {
    if [[ ! -d web/node_modules ]]; then
        echo "web/node_modules is missing: run ./tool.sh web-init" >&2
        exit 1
    fi
}

# The Pi has no Node, so schema, generated API and built frontend are
# committed. Builds all three afresh in a temp copy of web/ and fails if a
# committed one differs; the committed files stay untouched.
check_web_fresh() {
    local tmp stale=0
    tmp=$(mktemp -d)
    # Expanded now: tmp is local and gone when the trap runs at exit.
    trap "rm -rf '$tmp'" EXIT
    rsync -a --exclude node_modules web/ "$tmp/web/"
    ln -s "$PWD/web/node_modules" "$tmp/web/node_modules"
    poetry run python tools/export_openapi.py "$tmp/web/openapi.json" \
        >/dev/null
    (
        cd "$tmp/web"
        npm run --silent codegen >/dev/null
        npx vite build --outDir "$tmp/static" --logLevel warn
    )
    cmp -s "$tmp/web/openapi.json" web/openapi.json ||
        { echo "stale: web/openapi.json" >&2; stale=1; }
    cmp -s "$tmp/web/$GENERATED_API" "web/$GENERATED_API" ||
        { echo "stale: web/$GENERATED_API" >&2; stale=1; }
    diff -rq "$tmp/static" "$STATIC_DIR" >&2 ||
        { echo "stale: $STATIC_DIR" >&2; stale=1; }
    if [[ $stale -ne 0 ]]; then
        echo "run ./tool.sh web-build and commit the result" >&2
        exit 1
    fi
}

[[ $# -ge 1 ]] || usage
command=$1
shift

case "$command" in
    init)
        poetry install
        poetry run pre-commit install
        ;;
    run)
        poetry run python -m zeitmaschine "$@"
        ;;
    test)
        poetry run pytest "$@"
        ;;
    test-slow)
        # Exit code 5 means "no tests collected": fine while no slow tests exist.
        status=0
        HYPOTHESIS_PROFILE=ci poetry run pytest -m slow "$@" || status=$?
        [[ $status -eq 5 ]] && status=0
        exit "$status"
        ;;
    lint)
        require_web_modules
        poetry run black --check "${PY_PATHS[@]}"
        poetry run isort --check-only "${PY_PATHS[@]}"
        poetry run pylint "${PY_PATHS[@]}"
        npm --prefix web run lint
        check_web_fresh
        ;;
    fmt)
        require_web_modules
        poetry run isort "${PY_PATHS[@]}"
        poetry run black "${PY_PATHS[@]}"
        npm --prefix web run format
        ;;
    lock)
        # The runtime dependencies, pinned and hashed, for zm install.
        poetry export -f requirements.txt --only main -o requirements.lock
        ;;
    test-install)
        # zm install twice in a fresh 64-bit Trixie, as user xstage. A
        # container has no systemd, so the units are written, not enabled.
        docker run --rm --platform linux/arm64 -v "$PWD:/src:ro" \
            debian:trixie bash -euc '
            apt-get update -qq
            apt-get install -y -qq sudo python3 >/dev/null
            # On the Pi, systemd and udev bring these groups.
            groupadd --force input
            groupadd --force render
            useradd --create-home --groups sudo xstage
            echo "xstage ALL=(ALL) NOPASSWD:ALL" >/etc/sudoers.d/xstage
            mkdir -p /boot/firmware /etc/xdg/autostart
            printf "%s\n" "dtparam=audio=on" \
                "dtoverlay=gpio-key,gpio=22,keycode=1,label=Esc" \
                >/boot/firmware/config.txt
            echo "[Desktop Entry]" >/etc/xdg/autostart/timelapse.desktop
            checkout=/home/xstage/TimelapseRecorder
            mkdir "$checkout"
            tar -C /src --exclude=./.venv --exclude=./.git -cf - . |
                tar -C "$checkout" -xf -
            chown -R xstage: "$checkout"
            sudo -u xstage -H "$checkout/zm" install --no-systemd
            sudo -u xstage -H "$checkout/zm" install --no-systemd
            cat /boot/firmware/config.txt
            ls /etc/xdg/autostart /etc/systemd/system
        '
        ;;
    openapi)
        # The web API's schema, which the frontend's types come from.
        poetry run python tools/export_openapi.py
        ;;
    web-init)
        npm --prefix web ci
        ;;
    web-dev)
        # Serves the frontend with /api proxied to ./tool.sh run web --port 8000.
        require_web_modules
        npm --prefix web run dev -- "$@"
        ;;
    web-build)
        require_web_modules
        poetry run python tools/export_openapi.py
        npm --prefix web run codegen
        npm --prefix web run build
        ;;
    *)
        usage
        ;;
esac
