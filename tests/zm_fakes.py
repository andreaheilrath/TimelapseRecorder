"""Fake system commands for tests/test_zm.py: `zm_fakes.py NAME ARGS...`.

Each fake appends NAME and ARGS as a line to $ZM_FAKE_LOG, separated by
the ASCII unit separator, and acts on a small machine state in
$ZM_FAKE_STATE (JSON), after the commands' documented behaviour as far as
zm uses it. Standard library only: it runs with python -I -S for speed.
sudo, sync and journalctl are shell scripts, as zm calls sudo often: sudo
logs and runs the rest, so files under the fake root really change. A
newline in an argument (zm's web health check script) is logged as \\n.

The player is state["player"]: "beats" goes on beating, "silent" never
beats, "crashes" beats once per start and is restarted by systemd at each
sleep, "restarted" beats on from one start while systemd's NRestarts
grows, "early" beats on but names a start an hour ago. A started player
beats at once, or after state["first_frame_sleeps"] sleeps, then at each
sleep. A heartbeat of state["life"] names its commit, start and beats.

The web service is state["web"]: while its unit is active, "answers"
answers its health check with {"ok": true}, "not-ok" with {"ok": false};
"silent" never answers. python3 -c runs zm's real check against a file
with that answer, or a missing one. A unit in state["start_fails"] fails
to start, as systemctl start says. A commit in state["without_web"] is
from before the web service: git reset or pull to it removes
deploy/zeitmaschine-web.service from the checkout, and git cat-file -e
finds it not in that commit.

git's HEAD is state["head"] on state["branch"]; origin's main is
state["upstream"], which git fetch copies to state["fetched"], the
remote-tracking ref, and git checkout -B main checks out. git rev-list
names state["lost"], a commit no other branch has, if any; with
state["main_exists"] false there is no local branch main. HEAD is detached
on branch "HEAD"; state["tips"] holds the other branches' commits, as
checkout -B main leaves the one it came from. A commit without an entry
in state["locks"] has no requirements.lock. mv keeps each update status
zm writes for the screen in state["reports"]. flock fails while
state["locked"]. python -m zeitmaschine COMMAND sends its caller SIGTERM
if COMMAND is state["kills"], as systemd stopping the update unit would;
any fake does so, after it acted, on the state["kill_nth"]th call whose
name and arguments start with state["kill_at"] (e.g. "systemctl stop"),
or on each of them if kill_nth is a list.

NetworkManager knows the profile last loaded, state["nm_profile"], and
the client profile Atelier, and wlan0 runs the hotspot ("hotspot") or
Atelier ("client"), tries to join Atelier ("joining", as with a wrong
password) or is disconnected ("none"). A scan finds the SSIDs in
state["in_range"] and takes 3 s. sleep and scans move the clock in
$ZM_ROOT/proc/uptime, if there is one. With
state["radio"] "disabled" (no WLAN country) the hotspot does not come up;
nmcli says enabled and yes in German under a German locale, as nmcli(1)
warns, unless LC_ALL=C. The verb in state["nm_timeout"] switches but tells
of a timeout, as nmcli --wait does when NetworkManager is slow; with
state["up_kills_caller"] an up kills its caller, as a power cut would. A
load fails with "nmcli load" in state["broken"], or when the next of
state["load_refusals"] is true. A loaded zeitmaschine-join-* profile goes
to state["join_profiles"], its UUID to its file; up joins it ("joined") as
state["join_outcome"] says: "joins", or fails with "wrong-password",
"not-found" or "timeout" as nmcli says these, leaving wlan0 disconnected.
delete forgets the profile and its file; modify turns its autoconnect
on, as NetworkManager rewrites the file. A started zeitmaschine-wlan@
unit, or zeitmaschine-wlan-join, runs its ExecStart under the fake root,
its output going to journal.log next to $ZM_FAKE_LOG.
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SEPARATOR = "\x1f"
_TARGETS = ("zeitmaschine.target", "graphical.target")
_PLAYER = "zeitmaschine-player.service"
_WEB = "zeitmaschine-web.service"
_WEB_ANSWERS = {"answers": {"ok": True}, "not-ok": {"ok": False}}
_FAKES = Path(__file__)
_JOIN_UNIT = "zeitmaschine-wlan-join.service"
# What nmcli connection up says when the join fails, and its exit code.
_JOIN_FAILURES = {
    "wrong-password": (
        "Error: Connection activation failed: Secrets were required, but"
        " not provided.",
        4,
    ),
    "not-found": (
        "Error: Connection activation failed: The Wi-Fi network could not"
        " be found.",
        4,
    ),
    "timeout": ("Error: Timeout expired (45 seconds)", 3),
}
CLIENT_UUID = "0b3e5d1c-1111-4222-8333-944455556666"
CLIENT_SSID = "Atelier"


def main(name, args):
    """Log the call, then act as NAME; returns the exit code."""
    with open(os.environ["ZM_FAKE_LOG"], "a", encoding="utf-8") as log:
        line = SEPARATOR.join([name, *args]).replace("\n", "\\n")
        log.write(line + "\n")
    state_path = Path(os.environ["ZM_FAKE_STATE"])
    state = json.loads(state_path.read_text(encoding="utf-8"))
    code = _FAKES_BY_NAME.get(name, _nothing)(state, args)
    kill = _counts_to_kill(state, [name, *args])
    state_path.write_text(json.dumps(state), encoding="utf-8")
    if kill:
        os.kill(os.getppid(), signal.SIGTERM)
    return code


def _counts_to_kill(state, call):
    """Whether this call is the state["kill_nth"]th of state["kill_at"]."""
    at = state.get("kill_at")
    if not at or " ".join(call)[: len(at)] != at:
        return False
    state["kill_seen"] = state.get("kill_seen", 0) + 1
    nth = state.get("kill_nth", 1)
    return state["kill_seen"] in (nth if isinstance(nth, list) else [nth])


def _nothing(_state, _args):
    return 0


def _uname(state, _args):
    print(state["arch"])
    return 0


def _dpkg(state, _args):
    print(state["dpkg_arch"])
    return 0


def _dpkg_query(state, args):
    if args[-1] not in state["packages"]:
        print(f"dpkg-query: no packages found matching {args[-1]}")
        return 1
    print("installed", end="")
    return 0


def _apt_get(state, args):
    if args[0] == "install":
        state["packages"] += [a for a in args[1:] if not a.startswith("-")]
    return 0


def _id(state, args):
    if f"id {args[0]}" in state["broken"]:
        print(f"id: '{args[-1]}': no such user", file=sys.stderr)
        return 1
    if args == ["-u"]:
        print(state["uid"])
    elif args in (["-un"], ["-gn", state["user"]]):
        print(state["user"])
    else:
        print(" ".join(state["groups"]))
    return 0


def _usermod(state, args):
    state["groups"] += args[1].split(",")
    return 0


def _getent(state, args):
    print(f"{args[1]}:x:1000:1000::{state['home']}:/bin/bash")
    return 0


def _timedatectl(state, _args):
    print(state["timezone"])
    return 0


def _python3(state, args):
    if args == ["--version"]:
        print(f"Python {state['python']}")
        return 0
    if "-c" in args:  # -I -c SCRIPT URL TIMEOUT_S: the web health check
        return _web_health(state, args[args.index("-c") + 1 :])
    # -m venv --system-site-packages DIR
    python = Path(args[-1], "bin", "python")
    python.parent.mkdir(parents=True)
    _write_fake(python, "venv-python")
    return 0


def _web_health(state, args):
    """zm's check script, run for real against a file URL in place of
    the web service's address."""
    script, _url, timeout_s = args
    answer = Path(os.environ["ZM_FAKE_STATE"]).with_name("health.json")
    answer.unlink(missing_ok=True)
    if _WEB in state["active"] and state["web"] in _WEB_ANSWERS:
        answer.write_text(
            json.dumps(_WEB_ANSWERS[state["web"]]), encoding="utf-8"
        )
    return subprocess.run(
        [sys.executable, "-I", "-c", script, answer.as_uri(), timeout_s],
        check=False,
    ).returncode


def _venv_python(state, args):
    if "--require-hashes" in args:
        lock = Path(args[-1]).read_text(encoding="utf-8")
        if state["pip_fails"] and state["pip_fails"] in lock:
            print("ERROR: THESE PACKAGES DO NOT MATCH THE HASHES")
            return 1
    if args[:2] == ["-m", "zeitmaschine"] and args[2] == state["kills"]:
        os.kill(os.getppid(), signal.SIGTERM)
    if args[:2] == ["-m", "zeitmaschine"] and args[2] in state["failing"]:
        return 1
    return 0


def _beat(state, new_start=False):
    """The running player's next heartbeat; new_start: its first."""
    if new_start:
        commit = state["player_commit"] or state["head"]
        started = time.time() - (3600 if state["player"] == "early" else 0)
        state["life"] = {"commit": commit, "started": started, "beats": 0}
    state["life"]["beats"] += 1
    beat = Path(state["heartbeat"])
    beat.parent.mkdir(parents=True, exist_ok=True)
    beat.write_text(json.dumps(state["life"]) + "\n", encoding="utf-8")


def _tick(seconds):
    """Move the clock in the fake root's /proc/uptime on."""
    uptime = Path(os.environ.get("ZM_ROOT", ""), "proc/uptime")
    if uptime.is_file():
        now, idle = uptime.read_text(encoding="ascii").split()
        uptime.write_text(f"{float(now) + seconds:.2f} {idle}\n", "ascii")


def _sleep(state, args):
    _tick(float(args[0]))
    if _PLAYER not in state["active"]:
        return 0
    if state["first_frame_sleeps"]:
        state["first_frame_sleeps"] -= 1
        if not state["first_frame_sleeps"]:
            _beat(state, new_start=True)
        return 0
    if state["life"] is None:
        return 0
    if state["player"] in ("crashes", "restarted"):
        state["nrestarts"] += 1
    _beat(state, new_start=state["player"] == "crashes")
    return 0


def _systemctl(state, args):
    quiet = "--quiet" in args
    args = [a for a in args if a != "--quiet"]
    command, units = args[0], args[1:]
    if f"systemctl {command}" in state["broken"]:
        print(f"Job for {units[0]} failed.", file=sys.stderr)
        return 1
    if command == "is-enabled" and units[0] in state.get("masked", []):
        if not quiet:
            print("masked")
        return 1
    if command in ("is-enabled", "is-active"):
        known = state["enabled" if command == "is-enabled" else "active"]
        if not quiet:
            print("yes" if units[0] in known else "no")
        return 0 if units[0] in known else 1
    if command == "enable":
        state["enabled"] += units
    elif command == "get-default":
        print(state["default"])
    elif command == "set-default":
        state["default"] = units[0]
    elif command == "isolate":
        state["active"] = [a for a in state["active"] if a not in _TARGETS]
        state["active"].append(units[0])
    elif command == "show":  # -p NRestarts --value UNIT
        print(state["nrestarts"])
    elif command == "start":
        return _start(state, units[0])
    elif command == "stop":
        state["active"] = [a for a in state["active"] if a not in units]
    return 0


def _start(state, unit):
    if unit.startswith("zeitmaschine-wlan@") or unit == _JOIN_UNIT:
        return _run_oneshot(state, unit)
    if unit in state["start_fails"]:
        print(f"Job for {unit} failed.", file=sys.stderr)
        return 1
    state["active"].append(unit)
    if unit == _PLAYER:
        state["life"] = None
        if state["player"] != "silent" and not state["first_frame_sleeps"]:
            _beat(state, new_start=True)
    return 0


def _run_oneshot(state, unit):
    """The installed template unit's ExecStart for this instance; the
    state goes to the file and back, as the command changes it too."""
    root = os.environ["ZM_ROOT"]
    name, _, instance = unit.removesuffix(".service").partition("@")
    template = f"{name}@.service" if instance else unit
    text = Path(root, "etc/systemd/system", template).read_text(
        encoding="utf-8"
    )
    line = next(
        line for line in text.splitlines() if line.startswith("ExecStart=")
    )
    executable, *args = line.removeprefix("ExecStart=").split()
    state_path = Path(os.environ["ZM_FAKE_STATE"])
    state_path.write_text(json.dumps(state), encoding="utf-8")
    journal = Path(os.environ["ZM_FAKE_LOG"]).with_name("journal.log")
    with journal.open("a", encoding="utf-8") as out:
        code = subprocess.run(
            [root + executable, *[a.replace("%i", instance) for a in args]],
            stdout=out,
            stderr=out,
            check=False,
        ).returncode
    state.clear()
    state.update(json.loads(state_path.read_text(encoding="utf-8")))
    if code:
        print(f"Job for {unit} failed.", file=sys.stderr)
    return 1 if code else 0


def _profile(state):
    """The loaded profile's keys, sections ignored."""
    lines = (state["nm_profile"] or "").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def _nmcli(state, args):
    if not state["nm_running"]:
        print("Error: NetworkManager is not running.", file=sys.stderr)
        return 8
    profile = _profile(state)
    wlan = state["wlan"]
    active = {
        "hotspot": profile.get("uuid"),
        "none": "",
        "joined": state["joined"],
    }.get(wlan, CLIENT_UUID)
    if args[0] == "--wait":
        args = args[2:]
    listing = _listing(state, args, profile)
    if listing is not None:
        print(listing)
    elif args[-2:] == ["radio", "wifi"]:  # [-t] radio wifi
        return _radio(state)
    elif args[:2] == ["connection", "load"]:
        return _load(state, Path(args[2]))
    elif args[0] == "connection" and args[1] in (
        "up",
        "down",
        "delete",
        "modify",
    ):
        return _switch(state, args[1], args[3], profile)
    elif args[-1] == "--active":  # -t -f UUID connection show --active
        print(active)
    elif "device" in args:  # -t -f GENERAL.STATE,GENERAL.CON-UUID,... show
        _device(wlan, active)
    elif args[-1] not in (CLIENT_UUID, profile.get("uuid")):
        print(f"Error: {args[-1]} - no such connection profile.")
        return 10
    elif "802-11-wireless.ssid" in args:
        print(profile["ssid"] if args[-1] != CLIENT_UUID else CLIENT_SSID)
    else:  # -g connection.autoconnect connection show uuid UUID
        # A keyfile may leave out the default, yes.
        yes = profile.get("autoconnect", "true") == "true"
        print(
            ("ja" if yes else "nein") if _german() else ("yes" if yes else "no")
        )
    return 0


def _load(state, path):
    """nmcli connection load PATH: the hotspot's or one of join's."""
    refusals = state["load_refusals"]
    refused = refusals.pop(0) if refusals else False
    if refused or "nmcli load" in state["broken"]:
        print(f"Error: failed to load {path}.", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8")
    if path.name.startswith("zeitmaschine-join-"):
        uuid = next(
            line.removeprefix("uuid=")
            for line in text.splitlines()
            if line.startswith("uuid=")
        )
        state["join_profiles"][uuid] = str(path)
    else:
        state["nm_profile"] = text
    return 0


def _join_verb(state, verb, uuid):
    """nmcli connection up|delete|modify uuid UUID of one of join's
    profiles."""
    if verb == "modify":  # modify uuid UUID connection.autoconnect yes
        path = Path(state["join_profiles"][uuid])
        text = path.read_text(encoding="utf-8")
        path.write_text(
            text.replace("autoconnect=false", "autoconnect=true"),
            encoding="utf-8",
        )
        return 0
    if verb == "delete":
        Path(state["join_profiles"].pop(uuid)).unlink(missing_ok=True)
        if state["joined"] == uuid:
            state["wlan"], state["joined"] = "none", ""
        return 0
    outcome = state["join_outcome"]
    if outcome == "joins":
        state["wlan"], state["joined"] = "joined", uuid
        return 0
    state["wlan"] = "none"
    message, code = _JOIN_FAILURES[outcome]
    print(message, file=sys.stderr)
    return code


def _listing(state, args, profile):
    """What nmcli lists for zm's helper at boot, None for other calls."""
    if args[-1] == "general":  # -t -f RUNNING general
        return "running"
    if args[-2:] == ["connection", "show"]:  # -t -f UUID,TYPE
        return (
            f"{profile.get('uuid')}:802-11-wireless\n"
            f"{CLIENT_UUID}:802-11-wireless\n"
            "5f2c7a90-aaaa-4bbb-8ccc-0123456789ab:802-3-ethernet"
        )
    if "list" in args:  # -t -e no -f SSID device wifi list --rescan yes
        _tick(3)
        return "\n".join(["", "Nachbarn", *state["in_range"]])
    return None


def _device(wlan, active):
    """nmcli -t -f ... device show wlan0, every field zm, its helper and
    pi/network.py ask for."""
    print(
        "GENERAL.STATE:"
        + {
            "hotspot": "100 (connected)",
            "client": "100 (connected)",
            "joined": "100 (connected)",
            "joining": "60 (connecting (need authentication))",
            "none": "30 (disconnected)",
        }[wlan]
    )
    print(f"GENERAL.CON-UUID:{active}")
    address = {
        "hotspot": "10.42.0.1/24",
        "client": "192.168.1.20/24",
        "joined": "192.168.7.30/24",
    }
    if wlan in address:
        print(f"IP4.ADDRESS[1]:{address[wlan]}")


def _radio(state):
    """nmcli [-t] radio wifi; nmcli(1) promises words for scripts only
    with LC_ALL=C, so -t does not count here."""
    if "nmcli radio" in state["broken"]:
        print("Error: Could not create NMClient object.", file=sys.stderr)
        return 1
    german = {"enabled": "aktiviert", "disabled": "deaktiviert"}
    radio = state["radio"]
    print(german[radio] if _german() else radio)
    return 0


def _german():
    """Whether nmcli speaks German: the locale in gettext's order."""
    locale = next(
        (
            os.environ[name]
            for name in ("LC_ALL", "LC_MESSAGES", "LANG")
            if os.environ.get(name)
        ),
        "C",
    )
    return locale.startswith("de")


# pylint: disable-next=too-many-return-statements
def _switch(state, verb, uuid, profile):
    """nmcli connection up|down|delete|modify uuid UUID, as nmcli(1) and
    its errors."""
    if uuid in state["join_profiles"]:
        return _join_verb(state, verb, uuid)
    if uuid != profile.get("uuid"):
        print(f"Error: unknown connection '{uuid}'.", file=sys.stderr)
        return 10
    if verb == "down" and state["wlan"] != "hotspot":
        print(f"Error: '{uuid}' is not an active connection.", file=sys.stderr)
        print("Error: no active connection provided.", file=sys.stderr)
        return 10
    if verb == "up" and state["radio"] != "enabled":
        print(
            "Error: Connection activation failed: No suitable device found"
            " for this connection.",
            file=sys.stderr,
        )
        return 4
    if verb == "up" and state["up_kills_caller"]:
        os.kill(os.getppid(), signal.SIGKILL)
        return 137
    state["wlan"] = "hotspot" if verb == "up" else "client"
    if state["nm_timeout"] == verb:
        print("Error: Timeout expired (15 seconds)", file=sys.stderr)
        return 3
    return 0


def git_verb(args):
    """git's ARGS after -C REPO and any -c NAME=VALUE."""
    args = args[2:]  # -C REPO
    while args[:1] == ["-c"]:
        args = args[2:]
    return args


def _git(state, args):
    repo = Path(args[1])
    args = git_verb(args)
    if f"git {args[0]}" in state["broken"]:
        print(f"error: {args[0]} failed", file=sys.stderr)
        return 1
    query = {
        "rev-parse": _rev_parse,
        "cat-file": _cat_file,
        "fetch": _fetch,
        "rev-list": _rev_list,
        "symbolic-ref": _symbolic_ref,
    }.get(args[0])
    if query is not None:
        return query(state, args[1:])
    if args[0] == "status":
        print(" M zm" if state["dirty"] else "", end="")
    elif args[0] == "show":  # REV:requirements.lock
        print(state["locks"][args[1].split(":")[0]], end="")
    elif args[:2] == ["diff", "--name-only"]:  # A B -- PATH...
        paths = args[args.index("--") + 1 :]
        for path in state["changed"]:
            if any(path == p or path.startswith(p + "/") for p in paths):
                print(path)
    elif args[0] == "describe":
        print(state["head"][:7])
    elif args[:2] == ["remote", "get-url"]:
        print(state["origin"])
    elif args[0] in ("pull", "reset", "checkout"):
        _move_head(state, repo, args)
    return 0


def _move_head(state, repo, args):
    """git pull, reset --keep REV or checkout --quiet -B main
    refs/remotes/origin/main: HEAD and the checkout's files move."""
    if args[0] == "pull":
        state["head"] = state["upstream"]
    elif args[0] == "reset":
        state["head"] = args[-1]
    elif "-B" in args:  # --quiet -B main refs/remotes/origin/main
        if state["branch"] not in ("main", "HEAD"):
            state["tips"][state["branch"]] = state["head"]
        state["head"], state["branch"] = state["fetched"], "main"
    elif "--detach" in args:  # --quiet --detach REV
        state["head"], state["branch"] = args[-1], "HEAD"
    else:  # --quiet BRANCH
        state["branch"] = args[-1]
        state["head"] = state["tips"].pop(args[-1])
    if state["head"] in state["without_web"]:
        (repo / "deploy" / _WEB).unlink(missing_ok=True)
    lock = state["locks"].get(state["head"])
    if lock is not None:
        (repo / "requirements.lock").write_text(lock, encoding="utf-8")


def _fetch(state, _args):
    """git fetch origin +refs/heads/main:refs/remotes/origin/main."""
    state["fetched"] = state["upstream"]
    return 0


def _rev_list(state, _args):
    """git rev-list -n 1 TIPS --not ...: a commit only TIPS have."""
    print(state["lost"])
    return 0


def _cat_file(state, args):
    """git cat-file -e REV:PATH: the web unit is not in a commit from
    before it, the lock not in one without an entry in state["locks"]."""
    rev, path = args[args.index("-e") + 1].split(":", 1)
    if (path == f"deploy/{_WEB}" and rev in state["without_web"]) or (
        path == "requirements.lock" and rev not in state["locks"]
    ):
        print(
            f"fatal: path '{path}' does not exist in '{rev}'", file=sys.stderr
        )
        return 128
    return 0


def _rev_parse(state, args):
    if args == ["--abbrev-ref", "@{u}"]:
        if state["tracking"] is None:
            print("fatal: HEAD does not point to a branch", file=sys.stderr)
            return 128
        print(state["tracking"])
    elif args == ["--abbrev-ref", "HEAD"]:
        print(state["branch"])
    elif args[:2] == ["-q", "--verify"]:
        return _verify(state, args[2])
    else:
        print(state["upstream" if args == ["@{u}"] else "head"])
    return 0


def _verify(state, ref):
    """git rev-parse -q --verify REF: its commit, or nothing and 1."""
    branch = ref.removeprefix("refs/heads/")
    if ref.startswith("refs/remotes/origin/"):
        print(state["fetched"])
    elif branch == state["branch"]:
        print(state["head"])
    elif branch in state["tips"]:
        print(state["tips"][branch])
    elif branch == "main" and state["main_exists"]:
        print(state["head"])
    else:
        return 1
    return 0


def _symbolic_ref(state, _args):
    """git symbolic-ref -q --short HEAD: the branch, 1 if detached."""
    if state["branch"] == "HEAD":
        return 1
    print(state["branch"])
    return 0


def _flock(state, _args):
    return 1 if state["locked"] else 0


def _sha256sum(_state, _args):
    print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), " -")
    return 0


def _mv(state, args):
    # GNU mv -T renames onto DEST even if it is a link to a directory.
    source, dest = [arg for arg in args if not arg.startswith("-")]
    if dest.endswith("/update-status.json"):
        state["reports"].append(json.loads(Path(source).read_text("utf-8")))
    os.replace(source, dest)
    return 0


_FAKES_BY_NAME = {
    "uname": _uname,
    "dpkg": _dpkg,
    "dpkg-query": _dpkg_query,
    "apt-get": _apt_get,
    "id": _id,
    "usermod": _usermod,
    "getent": _getent,
    "timedatectl": _timedatectl,
    "python3": _python3,
    "venv-python": _venv_python,
    "systemctl": _systemctl,
    "git": _git,
    "sleep": _sleep,
    "sha256sum": _sha256sum,
    "mv": _mv,
    "flock": _flock,
    "nmcli": _nmcli,
}

_LOG_CALL = """{
  printf %s NAME
  for arg in "$@"; do printf '\\037%s' "$arg"; done
  printf '\\n'
} >>"$ZM_FAKE_LOG"
"""
_SH_FAKES = {
    "sudo": """while :; do
  case $1 in -u) shift 2 ;; -*) shift ;; *) break ;; esac
done
exec "$@"
""",
    "sync": "",
    "journalctl": "",
    "chgrp": "",
}


def _write_fake(path, name):
    """An executable that runs this file as fake NAME."""
    path.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -I -S "{_FAKES}" {name} "$@"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


def install(bin_dir):
    """Every fake as an executable in bin_dir."""
    bin_dir.mkdir()
    for name in _FAKES_BY_NAME:
        _write_fake(bin_dir / name, name)
    for name, script in _SH_FAKES.items():
        path = bin_dir / name
        log_call = _LOG_CALL.replace("NAME", name)
        path.write_text(f"#!/bin/sh\n{log_call}{script}", encoding="utf-8")
        path.chmod(0o755)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
